import { useEffect, useState } from "react";
import { getApiHealth } from "../api/client";

export default function Health() {
  const [body, setBody] = useState<string>("loading…");

  useEffect(() => {
    let cancelled = false;
    getApiHealth()
      .then((h) => {
        if (!cancelled) {
          setBody(`API: ${h.status} (${h.app_version})`);
        }
      })
      .catch((e: unknown) => {
        if (!cancelled) {
          setBody(`API unreachable: ${e instanceof Error ? e.message : String(e)}`);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return <section data-testid="api-health">{body}</section>;
}
