import { memo, useEffect, useRef } from "react";

import { originalUrl } from "../../api.js";
import { showCellInBox } from "../../lib/documentScroll.js";
import { fieldLabel } from "../../words.js";

/** Rows can be longer than the header when a comma went astray, so show every cell. */
const widthOf = (header, rows) => Math.max(header.length, ...rows.map(({ cells }) => cells.length));

/**
 * The rows as they came. `pointedField` is the field someone is looking at, and `sources`
 * says which cell it was read from. Rows without a `number` get no number column.
 */
export default function OriginalTable({ file, header, rows, sources = {}, pointedField = null, caption }) {
  const box = useRef(null);
  const [markedRow, markedColumn] = sources[pointedField] ?? [];
  const canPoint = Object.keys(sources).length > 0;
  const hasNumbers = rows[0]?.number !== undefined;
  const width = widthOf(header, rows);
  // A PDF or an email has lines of text instead of columns.
  const isText = file.kind !== undefined && file.kind !== "csv" && width <= 1;

  useEffect(() => {
    const cell = box.current?.querySelector("td[aria-current]");
    if (cell) showCellInBox(box.current, cell);
  }, [markedRow, markedColumn]);

  return (
    <section className="doc-original" aria-labelledby="original-title">
      <div className="doc-original-heading">
        <h2 id="original-title">The original</h2>
        <a className="doc-download" href={originalUrl(file.id)} download>
          Download <span className="file-name">{file.name}</span>
        </a>
      </div>
      {isText && rows.length > 0 && (
        <p className="quiet">These values were picked out of plain text, which can go wrong. Compare them before you load.</p>
      )}
      {rows.length === 0 && <p className="quiet">We cannot show this file here, but you can download it.</p>}
      {rows.length > 0 && (
        <>
          {pointedField !== null && markedRow && (
            <p className="quiet doc-whereabouts">
              {isText
                ? `${fieldLabel(pointedField)} is in line ${markedRow}`
                : `${fieldLabel(pointedField)} is in row ${markedRow}, column ${header[markedColumn - 1] || markedColumn}`}
            </p>
          )}
          {!(pointedField !== null && markedRow) && canPoint && (
            <p className="quiet doc-whereabouts">Point at a field to see where it came from</p>
          )}
          {/* It scrolls by itself, so the keyboard has to be able to reach it. */}
          <div className={isText ? "doc-rows doc-text" : "doc-rows"} ref={box} role="region" aria-label="Rows of the original" tabIndex={0}>
            <table>
              <caption className="visually-hidden">{caption}</caption>
              <thead>
                <tr>
                  {hasNumbers && <th scope="col">{isText ? "Line" : "Row"}</th>}
                  {Array.from({ length: width }, (_, index) => (
                    <th key={index} scope="col">
                      {isText ? "Text in the file" : (header[index] ?? "")}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row, index) => (
                  <Row
                    key={row.number ?? index}
                    row={row}
                    width={width}
                    markedColumn={row.number !== undefined && row.number === markedRow ? markedColumn : null}
                  />
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

/** Kept as it is unless its own mark moves, so pointing stays quick with 300 rows. */
const Row = memo(function Row({ row, width, markedColumn }) {
  return (
    <tr>
      {row.number !== undefined && <th scope="row">{row.number}</th>}
      {Array.from({ length: width }, (_, index) => (
        <td key={index} aria-current={markedColumn === index + 1 ? "true" : undefined}>
          {row.cells[index] ?? ""}
        </td>
      ))}
    </tr>
  );
});
