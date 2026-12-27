"use client";
/**
 * usePublicRoadmap.ts - is the curated roadmap public right now, and what is in it.
 * Why: the home page's main button and card must never lead to a page a visitor cannot open. Until the roadmap is published (and again after it
 * is taken back) `data` is null and the home page offers what it offered before. The hero and the card share one request.
 */
import { useQuery } from "@tanstack/react-query";
import { CURATED_ROADMAP_ID } from "@/components/Header";
import { getPublicRoadmap } from "./api";

export const usePublicRoadmap = () =>
  useQuery({ queryKey: ["public-roadmap", CURATED_ROADMAP_ID], queryFn: () => getPublicRoadmap(CURATED_ROADMAP_ID), retry: false, staleTime: 60_000 });
