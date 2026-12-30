/** Per confirmed download. The updater can start another transfer under the same version. */
export class TransferProgress {
  private segment = 1
  private last = -1
  private bytes = 0

  next(value: { percent: number, transferred: number }) {
    if (!Number.isFinite(value.percent) || value.percent < 0 || value.percent > 100) return
    const percent = Math.floor(value.percent)
    const bytes = Number.isSafeInteger(value.transferred) && value.transferred >= 0 ? value.transferred : undefined
    // A changed denominator alone does not prove a retry or a differential update.
    if (percent < this.last && bytes !== undefined && this.bytes > 0 && bytes >= this.bytes) {
      this.bytes = bytes
      return
    }
    if (percent < this.last && (this.last === 100 || this.last - percent >= 5 ||
      (bytes !== undefined && bytes < this.bytes && percent <= 1))) {
      ++this.segment
    } else if (percent <= this.last) {
      return
    }
    this.last = percent
    this.bytes = bytes ?? 0
    return { percent, ...(this.segment > 1 ? { segment: this.segment } : {}) }
  }
}
