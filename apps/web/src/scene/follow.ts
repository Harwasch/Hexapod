// Back to Places must stay there, even if the same phone is still scanning.
export function markVisit(id: string, scan: string) {
  const key = "scene-follow:" + id;
  if (sessionStorage.getItem(key) === scan) return false;
  sessionStorage.setItem(key, scan);
  return true;
}
