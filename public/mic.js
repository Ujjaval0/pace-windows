class Input extends AudioWorkletProcessor {
  constructor() {
    super()
    this.targetRate = 16000
    this.chunkSize = 640 // 40 ms at 16 kHz
    this.samples = new Int16Array(this.chunkSize)
    this.n = 0
    this.ratio = sampleRate / this.targetRate
    this.pos = 0
    this.prev = 0
  }

  pushSample(value) {
    const clamped = Math.max(-1, Math.min(1, value))
    this.samples[this.n++] = Math.round(clamped * 32767)
    if (this.n === this.chunkSize) {
      const out = this.samples
      this.port.postMessage(out.buffer, [out.buffer])
      this.samples = new Int16Array(this.chunkSize)
      this.n = 0
    }
  }

  process(inputs) {
    const input = inputs?.[0]?.[0]
    if (!input || !input.length) return true

    if (sampleRate === this.targetRate) {
      for (let i = 0; i < input.length; i++) this.pushSample(input[i])
      return true
    }

    // Linearly resample across chunk boundaries using `this.prev` for exact continuity.
    while (this.pos < input.length) {
      const idx = Math.floor(this.pos)
      if (idx + 1 >= input.length) break
      const frac = this.pos - idx
      const a = idx < 0 ? this.prev : input[idx]
      const b = input[idx + 1]
      this.pushSample(a + (b - a) * frac)
      this.pos += this.ratio
    }
    this.prev = input[input.length - 1]
    this.pos -= input.length
    return true
  }
}

registerProcessor('mic', Input)
