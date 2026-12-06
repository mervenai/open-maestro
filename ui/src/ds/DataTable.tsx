import type { ReactNode } from "react";

export interface Column<T> {
  key: string;
  header: string;
  cell: (row: T) => ReactNode;
  numeric?: boolean;
}

export interface DataTableProps<T> {
  caption: string;
  columns: Column<T>[];
  rows: T[];
  /** A unique key per row; `index` is there for rows with no unique field. */
  rowKey: (row: T, index: number) => string;
  isCurrent?: (row: T) => boolean;
  empty?: ReactNode;
}

/**
 * Why: Projects, Runs and the milestone lists all render the preview's
 * `.data-table` inside a horizontally scrollable `.table-wrap`.
 * What: generic typed table with a visually hidden caption, numeric
 * right-aligned columns and an `is-current` row highlight.
 * Test: render 2 rows → 2 body rows; `isCurrent` true → row has "is-current";
 * zero rows → the `empty` node in a single full-width cell.
 */
export function DataTable<T>({ caption, columns, rows, rowKey, isCurrent, empty }: DataTableProps<T>) {
  return (
    <div className="table-wrap">
      <table className="data-table">
        <caption className="visually-hidden">{caption}</caption>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.key} scope="col" className={c.numeric ? "num" : undefined}>
                {c.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={columns.length} className="muted">
                {empty ?? "Nothing to show."}
              </td>
            </tr>
          ) : (
            rows.map((row, index) => (
              <tr key={rowKey(row, index)} className={isCurrent?.(row) ? "is-current" : undefined}>
                {columns.map((c) => (
                  <td key={c.key} className={c.numeric ? "num" : undefined}>
                    {c.cell(row)}
                  </td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}
