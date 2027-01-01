"use client";
import { useQuery } from "@tanstack/react-query";
import { getPublicPath } from "./api";
import { samplePath } from "./landing";

export function useSamplePath() {
  const id = samplePath.roadmap_id;
  const { data } = useQuery({
    queryKey: ["public-path", id],
    queryFn: () => getPublicPath(id),
    retry: false,
    staleTime: 60_000,
  });
  return data ?? samplePath;
}
