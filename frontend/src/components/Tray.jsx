/** The desk tray, the app's own mark. `papers` puts invoices in it. */
export default function Tray({ papers = 0 }) {
  return (
    <svg className="tray" viewBox="0 0 160 112" aria-hidden="true">
      {papers > 2 && <Paper className="paper third" x={30} turn={-9} />}
      {papers > 1 && <Paper className="paper second" x={74} turn={8} />}
      {papers > 0 && <Paper className="paper first" x={52} turn={-1} />}
      <path
        className="tray-front"
        d="M10 62h34c4 0 6 2 7.5 5.500C55 76 66 82 80 82s25-6 28.5-14.500C110 64 112 62 116 62h34v28a14 14 0 0 1-14 14H24a14 14 0 0 1-14-14z"
      />
    </svg>
  );
}

function Paper({ className, x, turn }) {
  return (
    <g className={className}>
      <g transform={`rotate(${turn} ${x + 28} 50)`}>
        <rect x={x} y="8" width="56" height="78" rx="6" />
        <path d={`M${x + 11} 24h22M${x + 11} 35h34M${x + 11} 46h28`} />
      </g>
    </g>
  );
}
