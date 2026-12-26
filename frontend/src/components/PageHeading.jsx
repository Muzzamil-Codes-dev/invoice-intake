import { useViewFocus } from "../router.jsx";

/** The page's h1. It takes focus after a navigation, so screen readers start at the top. */
export default function PageHeading({ title, viewKey = "page", children }) {
  const ref = useViewFocus(viewKey);
  return (
    <div className="page-heading">
      <h1 ref={ref} tabIndex={-1}>
        {title}
      </h1>
      {children && <p className="lead">{children}</p>}
    </div>
  );
}
