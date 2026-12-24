// Keep the timer active through body decoding, not only until response headers arrive.
export async function withDeadline(signal, milliseconds, read) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) abort();
  signal?.addEventListener("abort", abort, {once:true});
  const timer = setTimeout(abort, milliseconds);
  try {
    return await read(controller.signal);
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  }
}


// Module requests cannot be aborted. Leave a slow route usable and ignore a late result.
export async function loadModule(promise) {
  let timer;
  const timeout = new Promise(resolve => { timer = setTimeout(() => resolve(null), 30000); });
  try {
    return await Promise.race([promise, timeout]);
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}
