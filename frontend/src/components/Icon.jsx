const SHAPES = {
  loaded: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  needs_person: (
    <>
      <circle cx="12" cy="8" r="3.5" />
      <path d="M5 19.5c.8-3.7 3.5-5.5 7-5.5s6.2 1.8 7 5.5" />
    </>
  ),
  duplicate: (
    <>
      <rect x="8.5" y="8.5" width="11" height="11" rx="2.5" />
      <path d="M15.5 5.5v-.5a1.5 1.5 0 0 0-1.5-1.5H6A2.5 2.5 0 0 0 3.5 6v8A1.5 1.5 0 0 0 5 15.5h.5" />
    </>
  ),
  rejected: <path d="M7 7l10 10M17 7L7 17" />,
  arrow: <path d="M5 12h14M13 6l6 6-6 6" />,
  warning: (
    <>
      <path d="M12 4.5l8.5 14.5h-17z" />
      <path d="M12 10v4M12 16.5v.1" />
    </>
  ),
  suggestion: (
    <>
      <path d="M6 4.5h12A2.5 2.5 0 0 1 20.5 7v7a2.5 2.5 0 0 1-2.5 2.5h-6L7.5 20v-3.5H6A2.5 2.5 0 0 1 3.5 14V7A2.5 2.5 0 0 1 6 4.5z" />
      <path d="M8 9h8M8 12.5h5" />
    </>
  ),
  file: (
    <>
      <path d="M6 3.5h8l4.5 4.5v12.5H6z" />
      <path d="M13.5 3.5V8.5h5" />
    </>
  ),
};

/** A small line drawing. Always decoration, so put words beside it. */
export default function Icon({ name, size = 18 }) {
  return (
    <svg className="icon" viewBox="0 0 24 24" width={size} height={size} aria-hidden="true">
      {SHAPES[name]}
    </svg>
  );
}
