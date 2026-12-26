import { useEffect } from "react";

/** Set the browser tab's title, such as "Needs a person | Invoice intake". */
export function usePageTitle(title) {
  useEffect(() => {
    document.title = title ? `${title} | Invoice intake` : "Invoice intake";
  }, [title]);
}
