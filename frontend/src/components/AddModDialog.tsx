import { useEffect, useState } from "react";
import { File, FolderOpen, Loader2 } from "lucide-react";
import { api, errorText, type BuildInfo, type BuildMod } from "@/lib/api";
import { pickDirectory, pickFile } from "@/lib/tauri";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { useT } from "@/lib/i18n";

/** Add one mod, by link or from this computer, to the player's own build. */
export function AddModDialog({ open, onClose, build, mods, onChanged }: {
  open: boolean;
  onClose: () => void;
  build: BuildInfo;
  mods: BuildMod[];
  onChanged: (name: string) => void;
}) {
  const t = useT();
  const [url, setUrl] = useState("");
  const [name, setName] = useState("");
  const [after, setAfter] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (open) { setUrl(""); setName(""); setAfter(""); setBusy(false); setError(""); }
  }, [open]);

  const submit = async () => {
    if (!url.trim()) { setError(t("builds.addModNoLink")); return; }
    setBusy(true);
    setError("");
    try {
      const r = await api.addBuildMod(build.key, { url: url.trim(), name: name.trim(), after });
      onChanged(r.name);
      onClose();
    } catch (e: any) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const browse = async (pick: () => Promise<string | null>) => {
    const path = await pick();
    if (path) setUrl(path);
  };

  return (
    <Dialog open={open} onClose={onClose} title={t("builds.addModTitle", { label: build.label })}>
      <div className="space-y-3">
        <p className="text-sm text-muted-foreground">{t("builds.addModHint")}</p>
        <div className="space-y-1.5">
          <label htmlFor="mod-link" className="block text-xs font-medium text-muted-foreground">{t("builds.addModLink")}</label>
          <Input id="mod-link" value={url} onChange={(e) => setUrl(e.target.value)}
            placeholder="https://deadlystream.com/files/file/..."
            onKeyDown={(e) => { if (e.key === "Enter") submit(); }} />
          <div className="flex gap-2">
            <Button variant="outline" size="sm"
              onClick={() => browse(() => pickFile(["zip", "7z", "rar", "exe"], t("builds.addModFile")))}>
              <File /> {t("builds.addModFile")}
            </Button>
            <Button variant="outline" size="sm" onClick={() => browse(() => pickDirectory(t("builds.addModFolder")))}>
              <FolderOpen /> {t("builds.addModFolder")}
            </Button>
          </div>
        </div>
        <div className="space-y-1.5">
          <label htmlFor="mod-name" className="block text-xs font-medium text-muted-foreground">{t("builds.addModName")}</label>
          <Input id="mod-name" value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <label htmlFor="mod-after" className="block text-xs font-medium text-muted-foreground">{t("builds.addModAfter")}</label>
          <Select id="mod-after" value={after} onChange={(e) => setAfter(e.target.value)}>
            <option value="">{t("builds.addModLast")}</option>
            {mods.map((m) => <option key={m.file_id} value={m.file_id}>{m.install_order}. {m.name}</option>)}
          </Select>
          <p className="text-xs text-muted-foreground">{t("builds.addModAfterHint")}</p>
        </div>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <div className="flex justify-end gap-2 pt-1">
          <Button variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
          <Button onClick={submit} disabled={busy}>
            {busy && <Loader2 className="animate-spin" />}
            {t("builds.addMod")}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
