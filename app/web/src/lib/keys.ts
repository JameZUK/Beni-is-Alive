// Stable React keys for objects that have no unique id (wire messages, events).
const ids = new WeakMap<object, number>();
let next = 1;

export function objKey(o: object): number {
  let id = ids.get(o);
  if (id === undefined) {
    id = next++;
    ids.set(o, id);
  }
  return id;
}
