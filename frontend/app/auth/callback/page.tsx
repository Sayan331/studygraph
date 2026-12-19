/**
 * auth/callback/page.tsx - where sign-in links arrive (GitHub's return trip and the email link). See components/AuthCallback.tsx.
 */
import { AuthCallback } from "@/components/AuthCallback";

export default function CallbackPage() {
  return (
    <section className="mx-auto max-w-md px-5 py-16">
      <AuthCallback />
    </section>
  );
}
