import { useEffect, useState } from "react";
import { api } from "@/lib/api";

/** Load a mod image through the backend, which an <img> tag cannot do by itself
 * because the request has to carry the app's access token. */
export function useBackendImage(url: string | null): { src: string | null; failed: boolean } {
  const [state, setState] = useState<{ src: string | null; failed: boolean }>({ src: null, failed: false });

  useEffect(() => {
    setState({ src: null, failed: false });
    if (!url) return;
    let alive = true;
    let objectUrl = "";
    api.image(url)
      .then((blob) => {
        if (!alive) return;
        objectUrl = URL.createObjectURL(blob);
        setState({ src: objectUrl, failed: false });
      })
      .catch(() => { if (alive) setState({ src: null, failed: true }); });
    return () => {
      alive = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [url]);

  return state;
}
