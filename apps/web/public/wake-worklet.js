// Runs on the browser's audio thread. The browser hands audio to
// process() in tiny blocks of 128 samples; this collects them into pieces
// of 1280 samples (80 ms at 16 kHz), the size the wake word detector
// expects, and posts each full piece to the page.

const FRAME_SAMPLES = 1280;

class WakeWordCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buffer = new Float32Array(FRAME_SAMPLES);
    this.filled = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;

    let offset = 0;
    while (offset < channel.length) {
      const count = Math.min(channel.length - offset, FRAME_SAMPLES - this.filled);
      this.buffer.set(channel.subarray(offset, offset + count), this.filled);
      this.filled += count;
      offset += count;

      if (this.filled === FRAME_SAMPLES) {
        this.port.postMessage(this.buffer.slice(0));
        this.filled = 0;
      }
    }
    return true; // keep the processor alive
  }
}

registerProcessor("wake-word-capture", WakeWordCapture);
