/**
 * page.tsx (landing) - the public home page: nav, hero with the real graph, how it works, real numbers, sample roadmaps, under the hood, final call
 * to action, footer. Visual reference: the maintainer's Webflow template (tokens measured 20 Dec 2026,);
 * text, layout code and assets are StudyGraph's own.
 */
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
      <Samples />
      <UnderTheHood />
      <FinalCta />
      <Footer />
    </>
  );
}
