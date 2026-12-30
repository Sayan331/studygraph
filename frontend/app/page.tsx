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
