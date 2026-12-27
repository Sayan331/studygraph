/**
 * settings/page.tsx - the Settings screen: provider, key, models, thinking level (the form is a client component), and the way to "My data".
 */
import Link from "next/link";
import { SettingsForm } from "@/components/SettingsForm";

export default function SettingsPage() {
  return (
    <section className="mx-auto max-w-2xl px-5 py-10">
      <h1 className="text-[2.6rem] font-normal leading-[1.05] tracking-[-0.045em]">Settings</h1>
      <p className="mt-2 text-muted">Bring your own key. Nothing here is sent anywhere until you start a roadmap or press Test key.</p>
      <div className="mt-8"><SettingsForm /></div>
      <div className="mt-10 border-t border-line pt-6">
        <h2 className="text-xl font-normal tracking-[-0.025em]">My data</h2>
        <p className="mt-2 text-sm text-muted">See what is stored for you and delete it.</p>
        <Link href="/settings/data" className="btn-secondary btn-sm mt-3">Open My data</Link>
      </div>
    </section>
  );
}
