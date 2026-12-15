import { describe, expect, it } from 'vitest'

import { groupItems } from './group'

describe('groupItems', () => {
  it('groups indexed items and keeps scalars together in original order', () => {
    const items = [
      { name: 'x', key: [] },
      { name: 'ship', key: ['A', 'B'] },
      { name: 'y', key: [] },
      { name: 'ship', key: ['A', 'C'] },
    ]
    const groups = groupItems(
      items,
      (i) => (i.key.length ? i.name : null),
      (id) => id.toUpperCase(),
    )
    expect(groups.map((g) => [g.title, g.items.length])).toEqual([
      [null, 2],
      ['SHIP', 2],
    ])
  })
})
