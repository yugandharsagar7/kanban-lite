import { CardTile } from './CardTile'
import type { Column } from './types'

// Header text for the final columns, which are nobody's turn. Checked by name,
// because the two final columns mean different things (docs/requirements.md).
const FINAL_COLUMN_LABELS: Record<string, string> = {
  Restocked: 'Done',
  Cancelled: 'Closed',
}

// One column: its name, whose turn it is, then its cards in order.
export function BoardColumn({ column }: { column: Column }) {
  const headingId = `column-${column.id}`
  const turn =
    FINAL_COLUMN_LABELS[column.name] ?? `Turn: ${column.responsible_role_name ?? 'not set'}`

  return (
    <section className="column" aria-labelledby={headingId}>
      <header className="column-header">
        <div>
          <h2 id={headingId}>{column.name}</h2>
          <p className="column-turn">{turn}</p>
        </div>
        <span className="column-count" aria-label={`${column.cards.length} cards`}>
          {column.cards.length}
        </span>
      </header>

      {column.cards.length === 0 ? (
        <p className="column-empty">No cards</p>
      ) : (
        <ul className="card-list">
          {column.cards.map((card) => (
            <li key={card.id}>
              <CardTile card={card} />
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
