import { useEffect, useRef, useState } from "react";
import { FileUp, Loader2 } from "lucide-react";
import { api, errorText, type BuildInfo } from "@/lib/api";
import { pickFile } from "@/lib/tauri";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { useT } from "@/lib/i18n";

interface AddBuildDialogProps {
  open: boolean;
  onClose: () => void;
  onAdded: (build: BuildInfo) => void;
  addLog: (message: string, tag?: string) => void;
  builds: BuildInfo[];
  /** The build on screen: ticked to begin with when it is an official one. */
  current?: BuildInfo;
}

/**
 * Make a build of the player's own: from the official builds, from a guide page
 * on the web, from both, or empty. They add and remove mods afterwards.
 */
export function AddBuildDialog({ open, onClose, onAdded, addLog, builds, current }: AddBuildDialogProps) {
  const t = useT();
  const [label, setLabel] = useState("");
  const [game, setGame] = useState("KOTOR1");
  const [url, setUrl] = useState("");
  const [sources, setSources] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Set once the player picks a game or build themselves.
  const picked = useRef(false);

  useEffect(() => {
    if (!open) return;
    setLabel(""); setUrl(""); setBusy(false); setError("");
    picked.current = false;
  }, [open]);

  useEffect(() => {
    // The list of builds can arrive after this opens, so tick the build on
    // screen then too, but never undo what the player picked.
    if (!open || picked.current) return;
    setGame(current?.game || "KOTOR1");
    setSources(current && !current.custom ? [current.key] : []);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, current?.key]);

  const official = builds.filter((b) => !b.custom && b.game === game);

  const run = async (make: () => Promise<{ build: BuildInfo }>) => {
    setBusy(true);
    setError("");
    try {
      const r = await make();
      addLog(t("builds.addBuildAdded", { label: r.build.label }), "success");
      onAdded(r.build);
      onClose();
    } catch (e: any) {
      setError(t("builds.addBuildFailed", { error: errorText(e) }));
    } finally {
      setBusy(false);
    }
  };

  const submit = () => {
    if (!label.trim()) { setError(t("builds.addBuildNoName")); return; }
    // Official order, so the first one ticked is not what decides.
    const ordered = official.filter((b) => sources.includes(b.key)).map((b) => b.key);
    run(() => api.addBuild(label.trim(), game, url.trim(), ordered));
  };

  const openShared = async () => {
    const path = await pickFile(["json"], t("builds.openShared"));
    if (!path) return;
    run(async () => {
      const r = await api.importBuild(path);
      if (r.missing_files.length) {
        addLog(t("builds.sharedMissing", { names: r.missing_files.join(", ") }), "warning");
      }
      return r;
    });
  };

  return (
    <Dialog open={open} onClose={onClose} title={t("builds.addBuildTitle")}>
      <div className="space-y-3">
        <p className="text-sm text-muted-foreground">{t("builds.addBuildHint")}</p>
        <div className="space-y-1.5">
          <label htmlFor="build-name" className="block text-xs font-medium text-muted-foreground">{t("builds.addBuildLabel")}</label>
          <Input id="build-name" value={label} onChange={(e) => setLabel(e.target.value)}
            placeholder={t("builds.addBuildLabelPlaceholder")} />
        </div>
        <div className="space-y-1.5">
          <label htmlFor="build-game" className="block text-xs font-medium text-muted-foreground">{t("builds.addBuildGame")}</label>
          <Select id="build-game" value={game} onChange={(e) => { picked.current = true; setGame(e.target.value); setSources([]); }}>
            <option value="KOTOR1">KOTOR 1</option>
            <option value="KOTOR2">KOTOR 2</option>
          </Select>
        </div>
        <fieldset className="space-y-1.5">
          <legend className="text-xs font-medium text-muted-foreground">{t("builds.startFrom")}</legend>
          {official.map((b) => (
            <div key={b.key} className="flex items-center gap-2 text-sm">
              <Checkbox
                checked={sources.includes(b.key)}
                onCheckedChange={() => {
                  picked.current = true;
                  setSources((s) => s.includes(b.key) ? s.filter((k) => k !== b.key) : [...s, b.key]);
                }}
                aria-label={b.label}
              />
              <span>{b.label}</span>
            </div>
          ))}
          <p className="text-xs text-muted-foreground">{t("builds.startFromHint")}</p>
        </fieldset>
        <div className="space-y-1.5">
          <label htmlFor="build-url" className="block text-xs font-medium text-muted-foreground">{t("builds.addBuildUrl")}</label>
          <Input id="build-url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://..."
            onKeyDown={(e) => { if (e.key === "Enter") submit(); }} />
        </div>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Button variant="ghost" size="sm" onClick={openShared} disabled={busy} className="mr-auto">
            <FileUp /> {t("builds.openShared")}
          </Button>
          <Button variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
          <Button onClick={submit} disabled={busy}>
            {busy && <Loader2 className="animate-spin" />}
            {t("builds.addBuildSubmit")}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
