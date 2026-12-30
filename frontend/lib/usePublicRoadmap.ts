"use client";
import { useQuery } from "@tanstack/react-query";
import { CURATED_ROADMAP_ID } from "@/components/Header";
import { getPublicRoadmap } from "./api";

export const usePublicRoadmap = () =>
  useQuery({ queryKey: ["public-roadmap", CURATED_ROADMAP_ID], queryFn: () => getPublicRoadmap(CURATED_ROADMAP_ID), retry: false, staleTime: 60_000 });
