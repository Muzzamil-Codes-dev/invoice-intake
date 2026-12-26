/**
 * How far a box has to scroll to show a cell, along one direction. Zero when it is in view.
 * `covered` is the part of the box that lies under its own sticky header.
 */
export function howFarToScroll(box, cell) {
  const start = box.start + box.covered;
  const isTooBig = cell.end - cell.start > box.end - start;
  if (cell.start < start || isTooBig) return cell.start - start;
  return Math.max(0, cell.end - box.end);
}

/** Bring a table cell into view by scrolling only the box around the table. */
export function showCellInBox(box, cell) {
  const outer = box.getBoundingClientRect();
  const inner = cell.getBoundingClientRect();
  const corner = box.querySelector("thead th").getBoundingClientRect();
  const top = outer.top + box.clientTop;
  const left = outer.left + box.clientLeft;
  box.scrollTop += howFarToScroll(
    { start: top, end: top + box.clientHeight, covered: corner.height },
    { start: inner.top, end: inner.bottom },
  );
  box.scrollLeft += howFarToScroll(
    { start: left, end: left + box.clientWidth, covered: corner.width },
    { start: inner.left, end: inner.right },
  );
}
