"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  CloudOff,
  ImagePlus,
  Mic,
  Save,
  Sparkles,
  Wifi,
  WifiOff,
} from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { FileDrop } from "@/components/ui/file-drop";
import { Modal } from "@/components/ui/modal";
import { ErrorState } from "@/components/ui/error-state";
import { useToast } from "@/components/ui/toast";
import { useListingFilterMeta, useCreateListing, useSubmitListing, useUploadListingImage, useVoiceListing, type VoiceExtraction } from "@/lib/hooks/listings";
import { useCrops } from "@/lib/hooks/crops";
import { itemsOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { GRADES, NIGERIAN_STATES, UNITS } from "@/lib/constants";
import { cn, formatNaira, formatQuantity } from "@/lib/utils";

const DRAFT_KEY = "agroconnect.listing.draft.v1";

const schema = z
  .object({
    crop_id: z.string().min(1, "Choose the crop you are listing."),
    crop_variety: z.string().optional(),
    quantity: z.string().min(1, "Enter the quantity available.").refine((v) => Number(v) > 0, "Quantity must be greater than zero."),
    unit: z.string().min(1, "Choose a unit."),
    quality_grade: z.string().optional(),
    harvest_date: z.string().optional(),
    description: z.string().max(600, "Keep your notes under 600 characters.").optional(),
    unit_price: z
      .string()
      .optional()
      .refine((v) => !v || Number(v) > 0, "Price must be greater than zero."),
    available_from: z.string().optional(),
    available_until: z.string().optional(),
    state: z.string().min(1, "Choose the state where the produce is."),
    lga: z.string().optional(),
    submit_for_review: z.boolean().optional(),
  })
  .refine(
    (values) => !values.available_from || !values.available_until || values.available_from <= values.available_until,
    { path: ["available_until"], message: "Available until must be after the start date." },
  );

type FormValues = z.infer<typeof schema>;

const STEP_FIELDS: (keyof FormValues)[][] = [
  ["crop_id", "crop_variety", "quantity", "unit"],
  ["quality_grade", "harvest_date", "description"],
  ["unit_price", "available_from", "available_until", "state", "lga"],
  ["submit_for_review"],
];

const STEPS = [
  { id: 1, title: "Crop and volume", hint: "What are you selling?" },
  { id: 2, title: "Quality and photos", hint: "Grade it and show it" },
  { id: 3, title: "Price and availability", hint: "When and for how much" },
  { id: 4, title: "Review and publish", hint: "Check and submit" },
];

function ListingWizard() {
  const router = useRouter();
  const { toast } = useToast();
  const meta = useListingFilterMeta();
  const crops = useCrops();
  const createListing = useCreateListing();
  const uploadImage = useUploadListingImage();
  const submitListing = useSubmitListing();
  const voice = useVoiceListing();

  const [step, setStep] = useState(1);
  const [files, setFiles] = useState<File[]>([]);
  const [voiceOpen, setVoiceOpen] = useState(false);
  const [voiceText, setVoiceText] = useState("");
  const [voiceAudio, setVoiceAudio] = useState<File | null>(null);
  const [extraction, setExtraction] = useState<VoiceExtraction | null>(null);
  const [lowData, setLowData] = useState(false);
  const [online, setOnline] = useState(true);
  const [draftAvailable, setDraftAvailable] = useState<FormValues | null>(null);
  const [draftSavedAt, setDraftSavedAt] = useState<string | null>(null);
  const [publishError, setPublishError] = useState<unknown>(null);

  const form = useForm<FormValues>({
    resolver: zodResolver(schema),
    mode: "onTouched",
    defaultValues: {
      crop_id: "",
      crop_variety: "",
      quantity: "",
      unit: "kg",
      quality_grade: "",
      harvest_date: "",
      description: "",
      unit_price: "",
      available_from: "",
      available_until: "",
      state: "Kwara",
      lga: "",
      submit_for_review: true,
    },
  });

  const values = form.watch();

  useEffect(() => {
    if (typeof navigator !== "undefined") setOnline(navigator.onLine);
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    return () => {
      window.removeEventListener("online", on);
      window.removeEventListener("offline", off);
    };
  }, []);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(DRAFT_KEY);
      if (raw) {
        const parsed = JSON.parse(raw) as { values?: FormValues; savedAt?: string; lowData?: boolean };
        if (parsed.values) {
          setDraftAvailable(parsed.values);
          setDraftSavedAt(parsed.savedAt ?? null);
          setLowData(Boolean(parsed.lowData));
        }
      }
    } catch {
      // corrupt draft is ignored; the user can start fresh
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      try {
        const payload = JSON.stringify({ values, savedAt: new Date().toISOString(), lowData });
        window.localStorage.setItem(DRAFT_KEY, payload);
        setDraftSavedAt(new Date().toISOString());
      } catch {
        // storage full or unavailable: autosave is best effort
      }
    }, 700);
    return () => clearTimeout(timer);
  }, [values, lowData]);

  useEffect(() => {
    document.documentElement.classList.toggle("low-data", lowData);
  }, [lowData]);

  const cropOptions = useMemo(() => {
    const fromMeta = meta.data?.crops;
    const list = fromMeta && fromMeta.length > 0 ? fromMeta : itemsOf(crops.data);
    return list.map((crop) => ({ value: crop.id, label: crop.name }));
  }, [meta.data, crops.data]);

  const unitOptions = useMemo(() => {
    const fromMeta = meta.data?.units;
    if (Array.isArray(fromMeta) && fromMeta.length > 0) {
      return fromMeta.map((unit) =>
        typeof unit === "string" ? { value: unit, label: unit.replace(/_/g, " ") } : { value: unit.code, label: unit.label },
      );
    }
    return UNITS.map((unit) => ({ value: unit.code, label: unit.label }));
  }, [meta.data]);

  const selectedCropName = cropOptions.find((c) => c.value === values.crop_id)?.label ?? "Produce";
  const price = Number(values.unit_price || 0);
  const quantity = Number(values.quantity || 0);
  const estimatedTotal = price > 0 && quantity > 0 ? price * quantity : null;

  const restoreDraft = useCallback(() => {
    if (!draftAvailable) return;
    form.reset(draftAvailable);
    setDraftAvailable(null);
    toast({ title: "Draft restored", tone: "success" });
  }, [draftAvailable, form, toast]);

  const discardDraft = useCallback(() => {
    window.localStorage.removeItem(DRAFT_KEY);
    setDraftAvailable(null);
    setDraftSavedAt(null);
    toast({ title: "Draft discarded", tone: "info" });
  }, [toast]);

  async function next() {
    const valid = await form.trigger(STEP_FIELDS[step - 1]);
    if (!valid) return;
    setStep((s) => Math.min(4, s + 1));
  }

  function back() {
    setStep((s) => Math.max(1, s - 1));
  }

  function applyExtraction() {
    const data = extraction?.extraction;
    if (!data) return;
    const crop = cropOptions.find(
      (option) => option.label.toLowerCase() === String(data.crop_name ?? "").toLowerCase(),
    );
    if (crop) form.setValue("crop_id", crop.value, { shouldValidate: true });
    if (data.quantity) form.setValue("quantity", String(data.quantity), { shouldValidate: true });
    if (data.unit) form.setValue("unit", data.unit, { shouldValidate: true });
    if (data.unit_price) form.setValue("unit_price", String(data.unit_price), { shouldValidate: true });
    if (data.quality_grade) form.setValue("quality_grade", data.quality_grade);
    if (data.harvest_date) form.setValue("harvest_date", data.harvest_date.slice(0, 10));
    if (data.state) form.setValue("state", data.state);
    if (data.lga) form.setValue("lga", data.lga);
    if (data.description) form.setValue("description", data.description);
    setVoiceOpen(false);
    setStep(2);
    toast({
      title: "Voice extraction applied",
      description: "Check every field before publishing — the agent may need correction.",
      tone: "success",
    });
  }

  async function runVoice() {
    try {
      const result = await voice.mutateAsync({ audio: voiceAudio, transcript: voiceText || undefined });
      setExtraction(result);
    } catch (err) {
      toast({ title: "Could not extract a listing", description: errorMessage(err), tone: "error" });
    }
  }

  async function publish() {
    const valid = await form.trigger();
    if (!valid) {
      setStep(1);
      return;
    }
    setPublishError(null);
    try {
      const listing = await createListing.mutateAsync({
        crop_id: values.crop_id,
        crop_variety: values.crop_variety || undefined,
        quantity: Number(values.quantity),
        unit: values.unit,
        unit_price: values.unit_price ? Number(values.unit_price) : undefined,
        quality_grade: values.quality_grade || undefined,
        harvest_date: values.harvest_date || undefined,
        available_from: values.available_from || undefined,
        available_until: values.available_until || undefined,
        state: values.state,
        lga: values.lga || undefined,
        description: values.description || undefined,
      });

      for (const file of files) {
        try {
          await uploadImage.mutateAsync({ listingId: listing.id, file });
        } catch (err) {
          toast({ title: `Photo ${file.name} failed to upload`, description: errorMessage(err), tone: "warning" });
        }
      }

      if (values.submit_for_review) {
        try {
          await submitListing.mutateAsync(listing.id);
        } catch (err) {
          toast({
            title: "Listing saved as draft",
            description: `Submission for review failed: ${errorMessage(err)}`,
            tone: "warning",
          });
        }
      }

      window.localStorage.removeItem(DRAFT_KEY);
      toast({ title: "Listing published", description: `${listing.reference} saved.`, tone: "success" });
      router.push(`/marketplace/${listing.id}`);
    } catch (err) {
      setPublishError(err);
      toast({ title: "Could not create the listing", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title="Create a listing"
        description="Four short steps. Your progress is saved on this device so a lost connection does not lose the work."
        breadcrumbs={[{ href: "/dashboard/farmer", label: "Farmer dashboard" }, { label: "New listing" }]}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={online ? "success" : "warning"} icon={online ? <Wifi className="size-3" aria-hidden="true" /> : <WifiOff className="size-3" aria-hidden="true" />}>
              {online ? "Online" : "Offline — draft saved locally"}
            </Badge>
            <Button variant="outline" onClick={() => setVoiceOpen(true)}>
              <Mic className="size-4" aria-hidden="true" /> Voice listing
            </Button>
          </div>
        }
      />

      {draftAvailable ? (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-forest-200 bg-forest-50 px-4 py-3">
          <p className="inline-flex items-center gap-2 text-sm text-forest-800">
            <CloudOff className="size-4" aria-hidden="true" />
            A saved draft was found{draftSavedAt ? ` from ${new Date(draftSavedAt).toLocaleString()}` : ""}.
          </p>
          <div className="flex gap-2">
            <Button size="sm" onClick={restoreDraft}>Restore draft</Button>
            <Button size="sm" variant="outline" onClick={discardDraft}>Discard</Button>
          </div>
        </div>
      ) : null}

      <ol className="mb-5 grid gap-2 sm:grid-cols-4" aria-label="Listing steps">
        {STEPS.map((item) => {
          const state = item.id === step ? "current" : item.id < step ? "done" : "upcoming";
          return (
            <li key={item.id}>
              <button
                type="button"
                onClick={() => item.id < step && setStep(item.id)}
                aria-current={state === "current" ? "step" : undefined}
                className={cn(
                  "w-full rounded-xl border-2 px-3 py-2.5 text-left",
                  state === "current" && "border-primary bg-forest-50",
                  state === "done" && "border-forest-200 bg-surface-elevated",
                  state === "upcoming" && "border-line bg-surface",
                )}
              >
                <span className="flex items-center gap-2 text-xs font-bold uppercase tracking-wide text-muted">
                  {state === "done" ? <Check className="size-3.5 text-forest-600" aria-hidden="true" /> : <span aria-hidden="true">{item.id}</span>}
                  Step {item.id}
                </span>
                <span className="mt-0.5 block text-sm font-semibold text-ink">{item.title}</span>
                <span className="block text-xs text-muted">{item.hint}</span>
              </button>
            </li>
          );
        })}
      </ol>

      <form onSubmit={form.handleSubmit(publish)} noValidate>
        <Card>
          <CardHeader title={STEPS[step - 1].title} description={STEPS[step - 1].hint} />
          <CardContent className="space-y-4">
            {step === 1 ? (
              <div className="grid gap-4 sm:grid-cols-2">
                <Select label="Crop" required placeholder="Choose a crop" options={cropOptions} error={form.formState.errors.crop_id?.message} {...form.register("crop_id")} />
                <Input label="Variety" optional placeholder="e.g. Roma tomato" error={form.formState.errors.crop_variety?.message} {...form.register("crop_variety")} />
                <Input
                  label="Quantity available"
                  type="number"
                  min={0}
                  step="0.01"
                  inputMode="decimal"
                  required
                  error={form.formState.errors.quantity?.message}
                  {...form.register("quantity")}
                />
                <Select label="Unit" required options={unitOptions} hint="The API converts to kilograms for matching." error={form.formState.errors.unit?.message} {...form.register("unit")} />
                <div className="sm:col-span-2">
                  <div className="rounded-lg border border-line bg-surface p-3 text-sm text-muted">
                    <p className="inline-flex items-center gap-1.5 font-semibold text-ink">
                      <Sparkles className="size-4 text-primary" aria-hidden="true" /> Low-data mode
                    </p>
                    <label className="mt-2 flex items-center gap-2">
                      <input type="checkbox" checked={lowData} onChange={(e) => setLowData(e.target.checked)} className="size-4 accent-forest-600" />
                      Hide decorative imagery and skip large photo uploads where possible.
                    </label>
                  </div>
                </div>
              </div>
            ) : null}

            {step === 2 ? (
              <div className="space-y-4">
                <div className="grid gap-4 sm:grid-cols-2">
                  <Select label="Quality grade" optional placeholder="Not graded" options={GRADES.map((g) => ({ value: g.value, label: g.label }))} hint="Grade A is premium, D is processing only." error={form.formState.errors.quality_grade?.message} {...form.register("quality_grade")} />
                  <Input label="Harvest date" type="date" optional error={form.formState.errors.harvest_date?.message} {...form.register("harvest_date")} />
                </div>
                <Textarea
                  label="Notes for buyers"
                  optional
                  maxLength={600}
                  hint="Variety, handling, packaging, anything a buyer should know."
                  error={form.formState.errors.description?.message}
                  {...form.register("description")}
                />
                <FileDrop
                  label="Photos"
                  multiple
                  files={files}
                  onFilesChange={setFiles}
                  hint="Up to 5 MB per photo. Photos are uploaded after the listing is created."
                  disabled={lowData}
                />
                {lowData ? <p className="text-xs text-muted">Low-data mode is on: photo uploads are disabled on this device.</p> : null}
              </div>
            ) : null}

            {step === 3 ? (
              <div className="grid gap-4 sm:grid-cols-2">
                <Input label="Unit price (₦)" type="number" min={0} step="0.01" inputMode="decimal" optional error={form.formState.errors.unit_price?.message} {...form.register("unit_price")} hint="Leave blank to accept quotes only." />
                <div className="flex items-end">
                  <p className="w-full rounded-lg border border-dashed border-line px-3 py-2 text-sm text-muted">
                    {estimatedTotal ? (
                      <>Estimated value at asking price: <strong className="text-ink">{formatNaira(estimatedTotal)}</strong></>
                    ) : (
                      "Estimated value appears when quantity and price are filled."
                    )}
                  </p>
                </div>
                <Input label="Available from" type="date" optional error={form.formState.errors.available_from?.message} {...form.register("available_from")} />
                <Input label="Available until" type="date" optional error={form.formState.errors.available_until?.message} {...form.register("available_until")} />
                <Select label="State" required options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))} error={form.formState.errors.state?.message} {...form.register("state")} />
                <Input label="LGA" optional placeholder="e.g. Asa" error={form.formState.errors.lga?.message} {...form.register("lga")} />
              </div>
            ) : null}

            {step === 4 ? (
              <div className="space-y-4">
                <dl className="grid gap-3 rounded-xl border border-line bg-surface p-4 sm:grid-cols-2">
                  <div>
                    <dt className="text-xs uppercase tracking-wide text-muted">Crop</dt>
                    <dd className="font-semibold text-ink">{selectedCropName}{values.crop_variety ? ` · ${values.crop_variety}` : ""}</dd>
                  </div>
                  <div>
                    <dt className="text-xs uppercase tracking-wide text-muted">Quantity</dt>
                    <dd className="font-semibold text-ink">{values.quantity ? formatQuantity(Number(values.quantity), values.unit) : "—"}</dd>
                  </div>
                  <div>
                    <dt className="text-xs uppercase tracking-wide text-muted">Price</dt>
                    <dd className="font-semibold text-ink">{values.unit_price ? `${formatNaira(Number(values.unit_price))} / ${values.unit.replace(/_/g, " ")}` : "Quotes only"}</dd>
                  </div>
                  <div>
                    <dt className="text-xs uppercase tracking-wide text-muted">Grade</dt>
                    <dd className="font-semibold text-ink">{values.quality_grade ? `Grade ${values.quality_grade}` : "Not graded"}</dd>
                  </div>
                  <div>
                    <dt className="text-xs uppercase tracking-wide text-muted">Location</dt>
                    <dd className="font-semibold text-ink">{values.state}{values.lga ? ` · ${values.lga}` : ""}</dd>
                  </div>
                  <div>
                    <dt className="text-xs uppercase tracking-wide text-muted">Availability</dt>
                    <dd className="font-semibold text-ink">
                      {values.available_from || "—"} {values.available_until ? `→ ${values.available_until}` : ""}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs uppercase tracking-wide text-muted">Photos</dt>
                    <dd className="font-semibold text-ink">{files.length} selected</dd>
                  </div>
                  <div>
                    <dt className="text-xs uppercase tracking-wide text-muted">Harvest</dt>
                    <dd className="font-semibold text-ink">{values.harvest_date || "—"}</dd>
                  </div>
                </dl>
                <label className="flex items-center gap-2 text-sm text-ink">
                  <input type="checkbox" className="size-4 accent-forest-600" {...form.register("submit_for_review")} />
                  Submit for moderation immediately after saving
                </label>
                <p className="text-xs text-muted">
                  Only submit produce you can supply. Moderation may reject unclear or duplicate listings.
                </p>
                {publishError ? <ErrorState error={publishError} title="Publishing failed" compact /> : null}
              </div>
            ) : null}
          </CardContent>
        </Card>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-xs text-muted" aria-live="polite">
            <Save className="size-3.5" aria-hidden="true" />
            {draftSavedAt ? `Draft saved ${new Date(draftSavedAt).toLocaleTimeString()}` : "Draft autosaves as you type"}
          </div>
          <div className="flex gap-2">
            {step > 1 ? (
              <Button variant="outline" onClick={back}>
                <ArrowLeft className="size-4" aria-hidden="true" /> Back
              </Button>
            ) : null}
            {step < 4 ? (
              <Button onClick={next}>
                Continue <ArrowRight className="size-4" aria-hidden="true" />
              </Button>
            ) : (
              <Button type="submit" loading={createListing.isPending || uploadImage.isPending || submitListing.isPending} loadingLabel="Publishing…">
                <ImagePlus className="size-4" aria-hidden="true" /> Publish listing
              </Button>
            )}
          </div>
        </div>
      </form>

      <Modal
        open={voiceOpen}
        onClose={() => setVoiceOpen(false)}
        title="Voice listing"
        description="Record a short description or type what you would say. The extraction is a draft you confirm."
        size="lg"
      >
        <div className="space-y-4">
          <FileDrop
            label="Audio recording"
            accept="audio/*"
            files={voiceAudio ? [voiceAudio] : []}
            onFilesChange={(next) => setVoiceAudio(next[0] ?? null)}
            maxSizeMb={10}
            hint="MP3, WAV or M4A up to 10 MB. Leave empty to use a transcript."
          />
          <Textarea
            label="Transcript"
            optional
            value={voiceText}
            onChange={(e) => setVoiceText(e.target.value)}
            placeholder="Example: I have 200 crates of tomato grade B in Asa, I want 18,000 naira per crate, ready next week."
            hint="Typing a transcript is the most reliable path when the transcription provider is not configured."
          />
          <div className="flex flex-wrap gap-2">
            <Button loading={voice.isPending} onClick={runVoice} disabled={!voiceText && !voiceAudio}>
              Extract listing details
            </Button>
            <Button variant="outline" onClick={() => setVoiceOpen(false)}>Cancel</Button>
          </div>
          {voice.isError ? <ErrorState error={voice.error} compact title="Extraction failed" /> : null}
          {extraction ? (
            <div className="rounded-xl border border-line bg-surface p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm font-semibold text-ink">Extraction</p>
                <div className="flex gap-1.5">
                  {extraction.extraction?.confidence !== undefined ? (
                    <Badge tone="info">Confidence {Math.round((extraction.extraction.confidence ?? 0) * 100)}%</Badge>
                  ) : null}
                  {extraction.extraction?.needs_confirmation ?? extraction.needs_confirmation ? (
                    <Badge tone="warning">Needs confirmation</Badge>
                  ) : null}
                </div>
              </div>
              <dl className="mt-2 grid grid-cols-2 gap-2 text-sm">
                <div><dt className="text-xs text-muted">Crop</dt><dd className="font-medium">{extraction.extraction?.crop_name ?? "—"}</dd></div>
                <div><dt className="text-xs text-muted">Quantity</dt><dd className="font-medium">{extraction.extraction?.quantity ?? "—"} {extraction.extraction?.unit ?? ""}</dd></div>
                <div><dt className="text-xs text-muted">Price</dt><dd className="font-medium">{extraction.extraction?.unit_price ? formatNaira(extraction.extraction.unit_price) : "—"}</dd></div>
                <div><dt className="text-xs text-muted">Grade</dt><dd className="font-medium">{extraction.extraction?.quality_grade ?? "—"}</dd></div>
              </dl>
              {extraction.transcript ? <p className="mt-2 text-xs text-muted">Transcript: {extraction.transcript}</p> : null}
              <Button className="mt-3" onClick={applyExtraction}>Apply to the listing</Button>
            </div>
          ) : null}
        </div>
      </Modal>
    </>
  );
}

export default function NewListingPage() {
  return (
    <AuthGuard roles={["farmer", "cooperative_manager"]}>
      <ListingWizard />
    </AuthGuard>
  );
}
