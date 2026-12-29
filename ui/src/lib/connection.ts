// Some webviews only report onLine. Treat the browser's data saver like a metered connection.
function connection() {
  return (navigator as Navigator & { connection?: EventTarget & { saveData?: boolean; metered?: boolean } }).connection;
}

export function network() {
  const info = connection();
  return { offline: navigator.onLine === false, metered: !!(info?.saveData || info?.metered) };
}

export function onNetworkChange(changed: () => void) {
  const info = connection();
  window.addEventListener('online', changed);
  window.addEventListener('offline', changed);
  info?.addEventListener?.('change', changed);
  return () => {
    window.removeEventListener('online', changed);
    window.removeEventListener('offline', changed);
    info?.removeEventListener?.('change', changed);
  };
}
