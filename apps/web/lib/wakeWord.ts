// Wake word detection ("Hey Rain"), running entirely in the browser.
//
// This is the openWakeWord pipeline. Audio goes through three small neural
// networks, one after another, every 80 milliseconds:
//
//   1. melspectrogram.onnx   sound wave  -> "mel" frames: how much energy is
//                            in each of 32 pitch bands, every 10 ms. This is
//                            a picture of the sound, close to how an ear
//                            hears it.
//   2. embedding_model.onnx  76 mel frames (about 0.8 s) -> 96 numbers that
//                            summarise what that stretch of speech sounds
//                            like. A general speech model made by Google.
//   3. hey_rain.onnx         the last 16 summaries (about 1.3 s) -> one
//                            score from 0 to 1: was that the wake phrase?
//                            This is the only part trained for Rain.
//
// The models run with ONNX Runtime, compiled to WebAssembly. No audio leaves
// the device at this stage.

// The small part of the ONNX Runtime API used here. Declared as a type so
// this file works with both the browser and the Node.js builds (the Node.js
// one is used to test this code against the original Python version).
type Tensor = { data: Float32Array; dims: readonly number[] };
type Session = {
  inputNames: readonly string[];
  outputNames: readonly string[];
  run(feeds: Record<string, unknown>): Promise<Record<string, Tensor>>;
};
export type OrtLike = {
  InferenceSession: { create(model: string | ArrayBuffer | Uint8Array): Promise<Session> };
  Tensor: new (type: "float32", data: Float32Array, dims: number[]) => unknown;
};

export const SAMPLE_RATE = 16000;
// The detector is fed audio in pieces of exactly this many samples (80 ms).
export const FRAME_SAMPLES = 1280;

const MEL_BANDS = 32;
const MEL_WINDOW = 76; // mel frames the embedding model looks at
const EMBEDDING_SIZE = 96;
const EMBEDDING_WINDOW = 16; // embeddings the wake word model looks at
// Extra audio from before the current piece, so mel frames that straddle
// two pieces are computed correctly.
const OVERLAP_SAMPLES = 480;

export type WakeWordModels = {
  melspectrogram: string | ArrayBuffer | Uint8Array;
  embedding: string | ArrayBuffer | Uint8Array;
  wakeWord: string | ArrayBuffer | Uint8Array;
};

export class WakeWordDetector {
  private constructor(
    private ort: OrtLike,
    private mel: Session,
    private embedding: Session,
    private wake: Session,
  ) {}

  static async load(ort: OrtLike, models: WakeWordModels): Promise<WakeWordDetector> {
    const [mel, embedding, wake] = await Promise.all([
      ort.InferenceSession.create(models.melspectrogram),
      ort.InferenceSession.create(models.embedding),
      ort.InferenceSession.create(models.wakeWord),
    ]);
    return new WakeWordDetector(ort, mel, embedding, wake);
  }

  // Rolling memory between calls.
  private tail = new Float32Array(OVERLAP_SAMPLES); // end of the previous audio
  private melFrames: Float32Array[] = []; // most recent mel frames
  private embeddings: Float32Array[] = []; // most recent embeddings
  private framesSeen = 0;

  reset(): void {
    this.tail = new Float32Array(OVERLAP_SAMPLES);
    this.melFrames = [];
    this.embeddings = [];
    this.framesSeen = 0;
  }

  // Feed one piece of audio: FRAME_SAMPLES samples at 16 kHz, as the browser
  // provides them (numbers from -1 to 1). Returns the wake word score, 0 to 1.
  async process(frame: Float32Array): Promise<number> {
    if (frame.length !== FRAME_SAMPLES) {
      throw new Error(`Expected ${FRAME_SAMPLES} samples, got ${frame.length}`);
    }

    // The models were trained on 16-bit audio, where samples run from
    // -32768 to 32767, so scale up to that range.
    const audio = new Float32Array(OVERLAP_SAMPLES + FRAME_SAMPLES);
    audio.set(this.tail, 0);
    for (let i = 0; i < FRAME_SAMPLES; i++) {
      audio[OVERLAP_SAMPLES + i] = Math.max(-32768, Math.min(32767, Math.round(frame[i] * 32767)));
    }
    this.tail = audio.slice(audio.length - OVERLAP_SAMPLES);

    // 1. Sound -> mel frames.
    const melOut = await this.mel.run({
      [this.mel.inputNames[0]]: new this.ort.Tensor("float32", audio, [1, audio.length]),
    });
    const melData = melOut[this.mel.outputNames[0]].data;
    for (let offset = 0; offset + MEL_BANDS <= melData.length; offset += MEL_BANDS) {
      const melFrame = new Float32Array(MEL_BANDS);
      for (let band = 0; band < MEL_BANDS; band++) {
        // The same rescaling openWakeWord applies, to match how the
        // embedding model was trained.
        melFrame[band] = melData[offset + band] / 10 + 2;
      }
      this.melFrames.push(melFrame);
    }
    if (this.melFrames.length > MEL_WINDOW * 2) {
      this.melFrames = this.melFrames.slice(-MEL_WINDOW * 2);
    }

    this.framesSeen += 1;
    if (this.melFrames.length < MEL_WINDOW) return 0; // not enough audio yet

    // 2. The last 76 mel frames -> one embedding.
    const window = new Float32Array(MEL_WINDOW * MEL_BANDS);
    const recent = this.melFrames.slice(-MEL_WINDOW);
    recent.forEach((melFrame, index) => window.set(melFrame, index * MEL_BANDS));
    const embeddingOut = await this.embedding.run({
      [this.embedding.inputNames[0]]: new this.ort.Tensor("float32", window, [1, MEL_WINDOW, MEL_BANDS, 1]),
    });
    this.embeddings.push(embeddingOut[this.embedding.outputNames[0]].data.slice(0, EMBEDDING_SIZE));
    if (this.embeddings.length > EMBEDDING_WINDOW) this.embeddings.shift();

    if (this.embeddings.length < EMBEDDING_WINDOW) return 0; // still warming up

    // 3. The last 16 embeddings -> the wake word score.
    const features = new Float32Array(EMBEDDING_WINDOW * EMBEDDING_SIZE);
    this.embeddings.forEach((embedding, index) => features.set(embedding, index * EMBEDDING_SIZE));
    const wakeOut = await this.wake.run({
      [this.wake.inputNames[0]]: new this.ort.Tensor("float32", features, [1, EMBEDDING_WINDOW, EMBEDDING_SIZE]),
    });
    return wakeOut[this.wake.outputNames[0]].data[0];
  }
}
