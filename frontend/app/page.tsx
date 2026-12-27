/**
 * page.tsx (landing) - the public home page: nav, hero with the real graph, how it works, real numbers, the curated roadmap (while it is public)
 * and the sample roadmap, under the hood, final call
 * to action, footer. Visual style follows a Webflow template (tokens measured 20 Dec 2026);
 * text, layout code and assets are StudyGraph's own.
 */
import { CuratedCard } from "@/components/landing/CuratedCard";
import { FinalCta } from "@/components/landing/FinalCta";
import { Footer } from "@/components/landing/Footer";
import { Hero } from "@/components/landing/Hero";
import { HowItWorks } from "@/components/landing/HowItWorks";
import { LandingNav } from "@/components/landing/LandingNav";
import { Numbers } from "@/components/landing/Numbers";
import { Samples } from "@/components/landing/Samples";
import { UnderTheHood } from "@/components/landing/UnderTheHood";

export default function Landing() {
  return (
    <>
      <LandingNav />
      <Hero />
      <HowItWorks />
      <Numbers />
      <CuratedCard />
      <Samples />
      <UnderTheHood />
      <FinalCta />
      <Footer />
    </>
  );
}
