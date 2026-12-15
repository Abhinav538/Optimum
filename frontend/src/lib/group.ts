export interface Group<T> {
  id: string
  title: string | null
  items: T[]
}

/**
 * Instances of an indexed variable/constraint are grouped under one header (so labels shrink to
 * "Seattle, Chicago"); scalar items share a single untitled group, in their original order.
 */
export function groupItems<T>(
  items: readonly T[],
  groupId: (item: T) => string | null,
  title: (id: string) => string,
): Group<T>[] {
  const groups: Group<T>[] = []
  const byId = new Map<string, Group<T>>()
  const scalars: Group<T> = { id: '__scalars__', title: null, items: [] }
  for (const item of items) {
    const id = groupId(item)
    if (id === null) {
      if (scalars.items.length === 0) groups.push(scalars)
      scalars.items.push(item)
      continue
    }
    let group = byId.get(id)
    if (!group) {
      group = { id, title: title(id), items: [] }
      byId.set(id, group)
      groups.push(group)
    }
    group.items.push(item)
  }
  return groups
}
