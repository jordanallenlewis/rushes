class SeekRequests {
  value = $state<{ t: number; id: number } | null>(null);
  private next = 0;

  request(t: number): void {
    if (Number.isFinite(t)) this.value = { t: Math.max(0, t), id: ++this.next };
  }

  consume(id: number): void {
    if (this.value?.id === id) this.value = null;
  }
}

export const seek = new SeekRequests();
