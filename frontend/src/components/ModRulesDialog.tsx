import { useState } from "react";
import { api, errorText, type BuildInfo, type BuildMod, type ModRules } from "@/lib/api";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { useT } from "@/lib/i18n";

type ListRule = "file_only" | "file_except" | "delete_before" | "delete_after";
const LISTS: ListRule[] = ["file_only", "file_except", "delete_before", "delete_after"];

/** How one mod of the player's own build is installed. Shown for one mod at a
    time, so it starts from that mod's saved choices. */
export function ModRulesDialog({ onClose, build, mod, onChanged }: {
  onClose: () => void;
  build: BuildInfo;
  mod: BuildMod;
  onChanged: () => void;
}) {
  const t = useT();
  const saved: ModRules = build.rules?.[mod.file_id] ?? {};
  const [option, setOption] = useState(saved.option ?? "");
  const [lists, setLists] = useState(() =>
    Object.fromEntries(LISTS.map((k) => [k, (saved[k] ?? []).join("\n")])) as Record<ListRule, string>);
  const [noOverwrite, setNoOverwrite] = useState(!!saved.no_overwrite);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const save = async (rules: ModRules) => {
    setBusy(true);
    setError("");
    try {
      await api.setBuildModRules(build.key, mod.file_id, rules);
      onChanged();
      onClose();
    } catch (e: any) {
      setError(errorText(e));
      setBusy(false);
    }
  };

  const submit = () => save({
    option: option.trim(),
    no_overwrite: noOverwrite,
    ...Object.fromEntries(LISTS.map((k) => [k, lists[k].split("\n").map((s) => s.trim()).filter(Boolean)])),
  });

  return (
    <Dialog open onClose={onClose} title={t("rules.title", { name: mod.name })} className="max-w-lg">
      <div className="max-h-[65vh] space-y-3 overflow-y-auto pr-1">
        <p className="text-sm text-muted-foreground">{t("rules.hint")}</p>
        <div className="space-y-1.5">
          <label htmlFor="rule-option" className="block text-xs font-medium text-muted-foreground">{t("rules.option")}</label>
          <Input id="rule-option" value={option} onChange={(e) => setOption(e.target.value)} />
          <p className="text-xs text-muted-foreground">{t("rules.optionHint")}</p>
        </div>
        {LISTS.map((k) => (
          <div key={k} className="space-y-1.5">
            <label htmlFor={`rule-${k}`} className="text-xs font-medium text-muted-foreground">{t(`rules.${k}`)}</label>
            <textarea
              id={`rule-${k}`}
              rows={2}
              value={lists[k]}
              onChange={(e) => setLists((prev) => ({ ...prev, [k]: e.target.value }))}
              className="w-full rounded-md border bg-background px-3 py-2 font-mono text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />
          </div>
        ))}
        <p className="text-xs text-muted-foreground">{t("rules.listHint")}</p>
        <div className="flex items-center gap-2 text-sm">
          <Checkbox checked={noOverwrite} onCheckedChange={() => setNoOverwrite((v) => !v)}
            aria-label={t("rules.noOverwrite")} />
          <span>{t("rules.noOverwrite")}</span>
        </div>
      </div>
      {error && <p role="alert" className="mt-3 text-sm text-destructive">{error}</p>}
      <div className="mt-4 flex gap-2">
        <Button variant="ghost" size="sm" className="mr-auto" disabled={busy} onClick={() => save({})}>
          {t("rules.reset")}
        </Button>
        <Button variant="ghost" onClick={onClose} disabled={busy}>{t("common.cancel")}</Button>
        <Button onClick={submit} disabled={busy}>{t("common.save")}</Button>
      </div>
    </Dialog>
  );
}
