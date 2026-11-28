/** Local view lifetime. Aborting a request does not prove SQL was interrupted. */
export type StopReason = 'bridge-disconnected' | 'host-teardown' | 'pagehide';

export class ViewLifecycle {
  private phase: 'active' | 'disconnected' | 'disposed' = 'active';
  private readonly calls = new Set<AbortController>();
  private readonly cleanups = new Set<() => void>();
  private readonly finalCleanups = new Set<() => void>();
  private readonly dom = new AbortController();

  get active(): boolean { return this.phase === 'active'; }
  get disposed(): boolean { return this.phase === 'disposed'; }
  get domSignal(): AbortSignal { return this.dom.signal; }

  beginCall(): AbortController | null {
    if (!this.active) return null;
    const call = new AbortController();
    this.calls.add(call);
    return call;
  }

  finishCall(call: AbortController): void { this.calls.delete(call); }

  addCleanup(cleanup: () => void): void {
    if (this.active) this.cleanups.add(cleanup);
    else cleanup();
  }

  addFinalCleanup(cleanup: () => void): void {
    if (this.disposed) cleanup();
    else this.finalCleanups.add(cleanup);
  }

  stop(reason: StopReason): boolean {
    if (this.disposed || (!this.active && reason === 'bridge-disconnected')) return false;
    const wasActive = this.active;
    this.phase = reason === 'bridge-disconnected' ? 'disconnected' : 'disposed';
    if (wasActive) {
      for (const call of this.calls) call.abort();
      this.calls.clear();
      this.runCleanups(this.cleanups);
    }
    if (this.disposed) {
      this.dom.abort();
      this.runCleanups(this.finalCleanups);
    }
    return true;
  }

  private runCleanups(cleanups: Set<() => void>): void {
    for (const cleanup of cleanups) {
      try { cleanup(); } catch { /* Continue releasing the remaining local resources. */ }
    }
    cleanups.clear();
  }
}

type Size = {width: number; height: number};
type SizeReporter = {
  measure: () => Size;
  observe: (queue: () => void) => () => void;
  schedule: (callback: () => void) => number;
  cancel: (handle: number) => void;
  send: (size: Size) => Promise<void>;
  onError: (error: unknown) => void;
};

/** One observer and at most one queued frame; no polling or protocol handling. */
export function startSizeReporter(options: SizeReporter): () => void {
  let stopped = false;
  let frame: number | null = null;
  let previous: Size | null = null;
  const queue = () => {
    if (stopped || frame !== null) return;
    frame = options.schedule(() => {
      frame = null;
      if (stopped) return;
      const size = options.measure();
      if (previous?.width === size.width && previous.height === size.height) return;
      previous = size;
      try {
        void options.send(size).catch(error => { if (!stopped) options.onError(error); });
      } catch (error) { if (!stopped) options.onError(error); }
    });
  };
  const disconnect = options.observe(queue);
  queue();
  return () => {
    if (stopped) return;
    stopped = true;
    if (frame !== null) options.cancel(frame);
    frame = null;
    disconnect();
  };
}
