// The audio engine: plays Rain's voice and listens to the microphone's
// loudness, both through the browser's Web Audio API.
//
// Web Audio works like a patch board. Sound sources are connected to
// processing nodes and finally to the speakers. An "analyser" node sits in
// the chain and reports how loud the sound passing through it is, which is
// what makes the orb move with the real audio.

function loudness(analyser: AnalyserNode | null, samples: Uint8Array<ArrayBuffer>): number {
  if (!analyser) return 0;
  analyser.getByteTimeDomainData(samples);

  // Samples are 0..255 with silence at 128. RMS (root mean square) is the
  // standard measure of loudness for a wave.
  let sum = 0;
  for (let i = 0; i < samples.length; i++) {
    const value = (samples[i] - 128) / 128;
    sum += value * value;
  }
  const rms = Math.sqrt(sum / samples.length);

  // Speech RMS is small (around 0.05 to 0.3), so scale it up to 0..1.
  return Math.min(1, rms * 3.5);
}

export class AudioEngine {
  private context: AudioContext | null = null;
  private outputAnalyser: AnalyserNode | null = null;
  private micAnalyser: AnalyserNode | null = null;
  private micStream: MediaStream | null = null;
  private micSource: MediaStreamAudioSourceNode | null = null;
  private current: AudioBufferSourceNode | null = null;
  private samples = new Uint8Array(new ArrayBuffer(1024));

  // Must first be called from a click: browsers don't allow audio to start
  // until the user has interacted with the page.
  private ensure(): AudioContext {
    if (!this.context) {
      this.context = new AudioContext();
      this.outputAnalyser = this.context.createAnalyser();
      this.outputAnalyser.fftSize = 1024;
      this.outputAnalyser.connect(this.context.destination);
    }
    if (this.context.state === "suspended") void this.context.resume();
    return this.context;
  }

  unlock(): void {
    this.ensure();
  }

  // Open the microphone. Echo cancellation removes Rain's own voice (coming
  // out of the speakers) from what the microphone picks up, which is what
  // makes it possible to keep listening while Rain talks.
  async startMic(): Promise<void> {
    if (this.micStream) return;
    const context = this.ensure();
    this.micStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true },
    });
    this.micSource = context.createMediaStreamSource(this.micStream);
    this.micAnalyser = context.createAnalyser();
    this.micAnalyser.fftSize = 1024;
    // Connected to the analyser only, never to the speakers.
    this.micSource.connect(this.micAnalyser);
  }

  // The live microphone stream, for sending to speech recognition.
  get stream(): MediaStream | null {
    return this.micStream;
  }

  stopMic(): void {
    this.micSource?.disconnect();
    this.micStream?.getTracks().forEach((track) => track.stop());
    this.micSource = null;
    this.micAnalyser = null;
    this.micStream = null;
  }

  // Turn downloaded MP3 bytes into audio the engine can play.
  decode(bytes: ArrayBuffer): Promise<AudioBuffer> {
    return this.ensure().decodeAudioData(bytes);
  }

  // Play one clip. The promise resolves when it finishes or is stopped.
  play(buffer: AudioBuffer): Promise<void> {
    const context = this.ensure();
    return new Promise((resolve) => {
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(this.outputAnalyser!);
      source.onended = () => {
        if (this.current === source) this.current = null;
        resolve();
      };
      this.current = source;
      source.start();
    });
  }

  stop(): void {
    try {
      this.current?.stop();
    } catch {
      // Already stopped.
    }
    this.current = null;
  }

  // A short two-note sound: rising when Rain wakes, falling when it goes
  // back to sleep. Built from plain sine waves, so no sound files are needed.
  chime(kind: "wake" | "sleep"): void {
    const context = this.ensure();
    const notes = kind === "wake" ? [660, 990] : [660, 440];
    const start = context.currentTime + 0.02;

    notes.forEach((frequency, index) => {
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      const at = start + index * 0.11;

      oscillator.type = "sine";
      oscillator.frequency.value = frequency;
      // Fade in and out quickly so the notes don't click.
      gain.gain.setValueAtTime(0, at);
      gain.gain.linearRampToValueAtTime(0.18, at + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.16);

      oscillator.connect(gain);
      // Played straight to the speakers, not through the analyser, so the
      // chime doesn't count as Rain "speaking".
      gain.connect(context.destination);
      oscillator.start(at);
      oscillator.stop(at + 0.18);
    });
  }

  outputLevel(): number {
    return loudness(this.outputAnalyser, this.samples);
  }

  micLevel(): number {
    return loudness(this.micAnalyser, this.samples);
  }
}
