"use client";

import { api } from "../api/client";
import type { Page, QualityAssessment, QualityGuide } from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useQualityAssessments(params: QueryParams = {}) {
  return useApiQuery<Page<QualityAssessment>>(["quality", "assessments", params], "/quality/assessments", { params });
}

export function useQualityAssessment(id: string | null | undefined) {
  return useApiQuery<QualityAssessment>(["quality", "assessment", id], id ? `/quality/assessments/${id}` : null);
}

export function useQualityGuide() {
  return useApiQuery<QualityGuide>(["quality", "guide"], "/quality/guide", { staleTime: 10 * 60_000 });
}

export function useAssessQuality() {
  return useApiMutation<QualityAssessment, { listing_id: string; file?: File | null; image_url?: string }>(
    ({ listing_id, file, image_url }) => {
      if (file) {
        const form = new FormData();
        form.append("listing_id", listing_id);
        form.append("image", file);
        return api.upload<QualityAssessment>("/quality/assess", form);
      }
      return api.post<QualityAssessment>("/quality/assess", { listing_id, image_url });
    },
    [["quality"]],
  );
}
