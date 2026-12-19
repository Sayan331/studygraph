"use client";
/**
 * SettingsForm.tsx - provider, API key, models and thinking level.
 * Why: StudyGraph is bring-your-own-key. Everything typed here is saved in this browser only (localStorage) and sent to our server
 * solely as request headers when a job starts or a key is tested. Model lists come from GET /models (the allow-list in models.yaml).
 */
import { useMutation, useQuery } from "@tanstack/react-query";
import { Eye, EyeOff, KeyRound, Loader2, ShieldCheck, Trash2 } from "lucide-react";
import { useState } from "react";
import { ApiError, getModels, testKey } from "@/lib/api";
import { EMPTY_CHOICE, llmHeaders, useSettings, type ThinkingLevel } from "@/lib/settings";
import { useHydrated } from "@/lib/useHydrated";

const THINKING_HELP: Record<ThinkingLevel, string> = {
  default: "Use the model's own default.",
  low: "A little reasoning first: a bit slower.",
  medium: "Balanced.",
  high: "Most careful and slowest; uses the most tokens. Only worth it on a paid key.",
};

const field = "mt-1 w-full rounded-lg border border-line bg-panel2 px-3 py-2 text-base";

/** Menu text for a model: its label plus the relative cost hint from models.yaml, e.g. "Claude Opus 5.5 (…) · most expensive". */
export function optionText(m: { label: string; cost_hint: string } | undefined, fallback = ""): string {
  if (!m) return fallback;
  return m.cost_hint ? `${m.label} · ${m.cost_hint}` : m.label;
}

const PROVIDER_LABELS: Record<string, string> = { gemini: "Google Gemini (free tier available)", anthropic: "Anthropic Claude (paid)", openai: "OpenAI ChatGPT (paid)" };
const providerLabel = (p: string): string => PROVIDER_LABELS[p] ?? p;

export function SettingsForm() {
  const hydrated = useHydrated();
  const s = useSettings();
  const models = useQuery({ queryKey: ["models"], queryFn: getModels });
  const [show, setShow] = useState(false);
  const test = useMutation({ mutationFn: () => testKey(llmHeaders(useSettings.getState())) });

  if (!hydrated || models.isLoading) return <p className="text-muted" role="status">Loading settings…</p>;
  if (models.isError || !models.data) {
    const message = models.error instanceof ApiError ? models.error.message : "Could not load the model list.";
    return <p className="rounded-lg border border-line bg-panel p-4" role="alert">{message}</p>;
  }

  const providers = Object.keys(models.data.providers);
  const prov = models.data.providers[s.provider] ?? models.data.providers[providers[0] ?? ""];
  const choice = s.choices[s.provider] ?? EMPTY_CHOICE;
  const key = s.keys[s.provider] ?? "";
  const strongInfo = prov?.models.find((m) => m.id === (choice.strongModel || prov.default_strong));

  return (
    <form className="space-y-7" onSubmit={(e) => e.preventDefault()} aria-label="Settings">
      <section aria-labelledby="h-provider">
        <h2 id="h-provider" className="text-lg font-semibold">Provider and key</h2>
        <label className="mt-3 block text-sm" htmlFor="provider">Provider</label>
        <select id="provider" className={field} value={s.provider} onChange={(e) => { s.setProvider(e.target.value); test.reset(); }}>
          {providers.map((p) => <option key={p} value={p}>{providerLabel(p)}</option>)}
        </select>

        <label className="mt-4 block text-sm" htmlFor="apikey">API key</label>
        <div className="flex gap-2">
          <input id="apikey" className={field} type={show ? "text" : "password"} autoComplete="off" spellCheck={false} placeholder="Paste your key"
            value={key} onChange={(e) => { s.setKey(s.provider, e.target.value.trim()); test.reset(); }} />
          <button type="button" className="mt-1 rounded-lg border border-line px-3" aria-label={show ? "Hide key" : "Show key"} onClick={() => setShow(!show)}>
            {show ? <EyeOff size={18} aria-hidden /> : <Eye size={18} aria-hidden />}
          </button>
        </div>
        <p className="mt-2 flex items-start gap-2 text-sm text-muted"><ShieldCheck size={18} className="mt-0.5 shrink-0" aria-hidden />
          Your key is saved only in this browser. It is sent to our server only as a header with the request that uses it, and is never stored there.
          ChatGPT and Claude subscriptions do not include API keys; Gemini has a free option.</p>

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <button type="button" disabled={!key || test.isPending} onClick={() => test.mutate()}
            className="inline-flex items-center gap-2 rounded-full bg-accent px-4 py-2 font-semibold text-black disabled:opacity-40">
            {test.isPending ? <Loader2 className="animate-spin" size={18} aria-hidden /> : <KeyRound size={18} aria-hidden />} Test key
          </button>
          <button type="button" disabled={!key} onClick={() => { s.clearKey(s.provider); test.reset(); }}
            className="inline-flex items-center gap-2 rounded-full border border-line px-4 py-2 disabled:opacity-40"><Trash2 size={16} aria-hidden /> Remove key</button>
        </div>
        <div aria-live="polite" className="mt-3 min-h-6 text-sm">
          {test.isSuccess && <p className="text-ok">Key works: {test.data.model} answered in {test.data.seconds.toFixed(1)} s.</p>}
          {test.isError && <p className="text-bad">{test.error.message}</p>}
        </div>
      </section>

      <section aria-labelledby="h-models">
        <h2 id="h-models" className="text-lg font-semibold">Models</h2>
        <p className="mt-1 text-sm text-muted">Fast work (short questions) and deep work (planning the roadmap). Leave on default unless you know you want a different model.</p>
        {([["cheapModel", "Fast model", prov?.default_cheap], ["strongModel", "Deep model", prov?.default_strong]] as const).map(([k, label, def]) => (
          <div key={k}>
            <label className="mt-4 block text-sm" htmlFor={k}>{label}</label>
            <select id={k} className={field} value={choice[k]} onChange={(e) => s.setChoice(s.provider, { [k]: e.target.value })}>
              <option value="">Default ({optionText(prov?.models.find((m) => m.id === def), def ?? "")})</option>
              {prov?.models.filter((m) => m.id !== def).map((m) => <option key={m.id} value={m.id}>{optionText(m)}</option>)}
            </select>
          </div>
        ))}
        {prov && !prov.live_verified && <p role="note" className="mt-3 rounded-lg border border-line bg-panel p-3 text-sm">Not live-verified: this provider is wired up and tested with mocks only, because it has not been run with a real key yet. It may need small fixes.</p>}
        {strongInfo?.note && <p className="mt-2 text-sm text-muted">{strongInfo.label}: {strongInfo.note}</p>}
      </section>

      <section aria-labelledby="h-think">
        <h2 id="h-think" className="text-lg font-semibold">Thinking level</h2>
        <label className="mt-3 block text-sm" htmlFor="thinking">How hard the deep model reasons before answering</label>
        <select id="thinking" className={field} value={choice.thinking} disabled={!strongInfo?.thinking}
          onChange={(e) => s.setChoice(s.provider, { thinking: e.target.value as ThinkingLevel })}>
          {models.data.thinking_levels.map((t) => <option key={t} value={t}>{t[0]?.toUpperCase()}{t.slice(1)}</option>)}
        </select>
        <p className="mt-2 text-sm text-muted">{strongInfo?.thinking ? THINKING_HELP[choice.thinking] : "The selected deep model does not support thinking levels."}
          {" "}More thinking means slower answers and more tokens.</p>
      </section>
    </form>
  );
}
