/**
 * settings/page.tsx - the Settings screen: provider, key, models, thinking level (the form is a client component).
 */
import { SettingsForm } from "@/components/SettingsForm";

export default function SettingsPage() {
  return (
    <section className="mx-auto max-w-2xl px-5 py-10">
      <h1 className="text-3xl font-bold">Settings</h1>
      <p className="mt-2 text-muted">Bring your own key. Nothing here is sent anywhere until you start a roadmap or press Test key.</p>
      <div className="mt-8"><SettingsForm /></div>
    </section>
  );
}
