/**
 * sign-in/page.tsx - the sign-in screen (GitHub or an email link). Anyone may open it; the form is a client component.
 */
import { SignInForm } from "@/components/SignInForm";

export default function SignInPage() {
  return (
    <section className="mx-auto max-w-md px-5 py-12">
      <h1 className="text-[2.4rem] font-normal leading-[1.05] tracking-[-0.045em]">Sign in</h1>
      <p className="mb-8 mt-2 text-muted">Your roadmaps and progress are private to you, so we need to know who you are.</p>
      <SignInForm />
    </section>
  );
}
