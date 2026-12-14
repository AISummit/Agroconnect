"use client";

import { useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type {
  Listing,
  ListingFiltersMeta,
  Match,
  Page,
  QualityAssessment,
} from "../api/types";
import { useApiMutation, useApiQuery, type QueryParams } from "./helpers";

export function useListings(params: QueryParams = {}) {
  return useApiQuery<Page<Listing>>(["listings", params], "/listings", {
    params,
    keepPrevious: true,
  });
}

export function useListing(id: string | null | undefined) {
  return useApiQuery<Listing>(["listing", id], id ? `/listings/${id}` : null);
}

export function useMyListings(params: QueryParams = {}) {
  return useApiQuery<Page<Listing>>(["listings", "mine", params], "/listings/mine", {
    params,
    keepPrevious: true,
  });
}

export function useListingMatches(id: string | null | undefined) {
  return useApiQuery<Page<Match> | Match[]>(["listing", id, "matches"], id ? `/listings/${id}/matches` : null);
}

export function useListingFilterMeta() {
  return useApiQuery<ListingFiltersMeta>(["listings", "meta", "filters"], "/listings/meta/filters", {
    staleTime: 5 * 60_000,
  });
}

export interface ListingDraftPayload {
  crop_id: string;
  quantity: number;
  unit: string;
  unit_price?: number;
  quality_grade?: string;
  harvest_date?: string;
  available_from?: string;
  available_until?: string;
  state?: string;
  lga?: string;
  description?: string;
  crop_variety?: string;
  farm_id?: string;
  photos?: string[];
}

export function useCreateListing() {
  const queryClient = useQueryClient();
  return useApiMutation<Listing, ListingDraftPayload>(async (payload) => {
    const listing = await api.post<Listing>("/listings", payload);
    void queryClient.invalidateQueries({ queryKey: ["listings"] });
    return listing;
  }, [["listings"]]);
}

export function useUpdateListing(id: string) {
  return useApiMutation<Listing, Partial<ListingDraftPayload>>(
    (payload) => api.patch<Listing>(`/listings/${id}`, payload),
    [["listing", id], ["listings"]],
  );
}

export function useDeleteListing() {
  return useApiMutation<null, string>((id) => api.delete<null>(`/listings/${id}`), [["listings"]]);
}

export function useSubmitListing() {
  return useApiMutation<Listing, string>((id) => api.post<Listing>(`/listings/${id}/submit`), [["listings"]]);
}

export function useModerateListing() {
  return useApiMutation<Listing, { id: string; decision: "approve" | "reject"; note?: string }>(
    ({ id, decision, note }) => api.post<Listing>(`/listings/${id}/moderate`, { decision, note }),
    [["listings"], ["admin", "listings"]],
  );
}

export function useReserveListing() {
  return useApiMutation<{ reservation?: Record<string, unknown>; listing?: Listing }, { id: string; quantity: number }>(
    ({ id, quantity }) => api.post(`/listings/${id}/reserve`, { quantity }),
    [["listings"]],
  );
}

export function useRefreshListing() {
  return useApiMutation<Listing, string>((id) => api.post<Listing>(`/listings/${id}/refresh`), [["listings"]]);
}

export function useUploadListingImage() {
  return useApiMutation<{ id?: string; url?: string }, { listingId: string; file: File }>(
    ({ listingId, file }) => {
      const form = new FormData();
      form.append("file", file);
      return api.upload(`/listings/${listingId}/images`, form);
    },
    [["listings"]],
  );
}

export function useDeleteListingImage() {
  return useApiMutation<null, { listingId: string; imageId: string }>(
    ({ listingId, imageId }) => api.delete<null>(`/listings/${listingId}/images/${imageId}`),
    [["listings"]],
  );
}

export interface VoiceExtraction {
  extraction?: {
    crop_name?: string | null;
    crop_id?: string | null;
    quantity?: number | null;
    unit?: string | null;
    unit_price?: number | null;
    quality_grade?: string | null;
    harvest_date?: string | null;
    state?: string | null;
    lga?: string | null;
    description?: string | null;
    needs_confirmation?: boolean;
    confidence?: number;
    [key: string]: unknown;
  };
  transcript?: string;
  needs_confirmation?: boolean;
  draft?: Partial<ListingDraftPayload>;
  [key: string]: unknown;
}

export function useVoiceListing() {
  return useApiMutation<VoiceExtraction, { audio?: File | null; transcript?: string }>(
    ({ audio, transcript }) => {
      const form = new FormData();
      if (audio) form.append("audio", audio);
      if (transcript) form.append("transcript", transcript);
      return api.upload<VoiceExtraction>("/listings/voice", form);
    },
    [["listings"]],
  );
}

export function useListingQuality(listingId: string | null | undefined) {
  return useApiQuery<QualityAssessment[] | Page<QualityAssessment>>(
    ["quality", "assessments", { listing_id: listingId }],
    listingId ? `/quality/assessments?listing_id=${listingId}` : null,
  );
}
