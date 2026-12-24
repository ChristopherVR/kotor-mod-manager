import { useState } from "react";
import { ImageOff } from "lucide-react";
import { useBackendImage } from "@/lib/useBackendImage";
import { Lightbox } from "@/components/Lightbox";
import { useT } from "@/lib/i18n";

interface ScreenshotsProps {
  images: string[];
}

// One thumbnail. Clicking it hands the loaded image to the lightbox.
function Shot({ url, onOpen }: { url: string; onOpen: (src: string) => void }) {
  const t = useT();
  const { src, failed } = useBackendImage(url);
  const [broken, setBroken] = useState(false);
  return (
    <button
      type="button"
      onClick={() => src && !broken && onOpen(src)}
      title={t("modDetail.openScreenshot")}
      className="group relative flex size-24 items-center justify-center overflow-hidden rounded-md border bg-muted"
    >
      {failed || broken ? (
        <ImageOff className="size-5 text-muted-foreground" />
      ) : src && (
        <img
          src={src}
          alt=""
          className="size-full object-cover transition-transform group-hover:scale-105"
          onError={() => setBroken(true)}
        />
      )}
    </button>
  );
}

// Thumbnail grid of mod screenshots. Images load through the authenticated
// backend proxy (DeadlyStream hotlink-protects the raw URLs). Clicking a
// thumbnail enlarges it in an in-app lightbox (never opens a browser tab).
export function Screenshots({ images }: ScreenshotsProps) {
  const t = useT();
  const [lightbox, setLightbox] = useState<string | null>(null);

  if (images.length === 0) return null;

  return (
    <section className="space-y-2">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {t("modDetail.screenshots")}
      </h3>
      <div className="flex flex-wrap gap-2">
        {images.slice(0, 12).map((raw, i) => (
          <Shot key={`${raw}-${i}`} url={raw} onOpen={setLightbox} />
        ))}
      </div>
      {lightbox && <Lightbox src={lightbox} onClose={() => setLightbox(null)} />}
    </section>
  );
}
