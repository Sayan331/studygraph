/**
 * supabase.ts - the one Supabase client in the browser (sign-in only; StudyGraph's data goes through our own API, never straight to Supabase).
 * Why:
 * - It reads two PUBLIC values from .env.local: the project address and the publishable key (`sb_publishable_...`). The publishable key is made to
 *   be public; what protects the data is the database lockdown (migration 010) and our API checking every request. No secret key is ever used here.
 * - PKCE flow: the sign-in link comes back with a short one-time `code` (not a token in the address), which this browser swaps for a session.
 * - The session (login token) is kept by supabase-js in this browser's localStorage under `studygraph.auth` and renewed automatically.
 * - The client is created lazily and only in the browser, so server-side rendering never touches it.
 */
import { createClient, type SupabaseClient } from "@supabase/supabase-js";

const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const publishableKey = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;

/** False when .env.local lacks the two values: the sign-in page then says what is missing instead of failing mysteriously. */
export const authConfigured = Boolean(url && publishableKey);

let client: SupabaseClient | null = null;

export function getSupabase(): SupabaseClient | null {
  if (!authConfigured || typeof window === "undefined") return null;
  client ??= createClient(url!, publishableKey!, {
    auth: { flowType: "pkce", persistSession: true, autoRefreshToken: true, detectSessionInUrl: false, storageKey: "studygraph.auth" },
  });
  return client;
}

/** The current login token for the API's Authorization header, or null when nobody is signed in. Renews an old token first. */
export async function accessToken(): Promise<string | null> {
  const supabase = getSupabase();
  if (!supabase) return null;
  const { data } = await supabase.auth.getSession();
  return data.session?.access_token ?? null;
}
