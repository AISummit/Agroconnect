/** Small id generator: no extra dependency, collision-safe enough for one device. */
export function makeId(prefix = ""): string {
  const time = Date.now().toString(36);
  const random = Math.random().toString(36).slice(2, 10);
  return `${prefix}${time}${random}`;
}
