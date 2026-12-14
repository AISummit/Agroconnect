"use client";

import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { ArrowRight, FilePlus2 } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { ErrorState } from "@/components/ui/error-state";
import { useToast } from "@/components/ui/toast";
import { useCreateDemand } from "@/lib/hooks/demand";
import { useCrops } from "@/lib/hooks/crops";
import { itemsOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { GRADES, NIGERIAN_STATES, UNITS } from "@/lib/constants";
import { formatNaira } from "@/lib/utils";

const schema = z
  .object({
    crop_id: z.string().min(1, "Choose the crop you need."),
    quantity: z.string().min(1, "Enter the quantity required.").refine((v) => Number(v) > 0, "Quantity must be greater than zero."),
    unit: z.string().min(1, "Choose a unit."),
    quality_grade_min: z.string().optional(),
    max_unit_price: z.string().optional().refine((v) => !v || Number(v) > 0, "Price must be greater than zero."),
    budget_min: z.string().optional(),
    budget_max: z.string().optional(),
    state: z.string().min(1, "Choose the delivery state."),
    lga: z.string().optional(),
    delivery_address: z.string().optional(),
    required_by: z.string().optional(),
    notes: z.string().max(600, "Keep notes under 600 characters.").optional(),
    is_recurring: z.boolean().optional(),
    recurrence_rule: z.string().optional(),
  })
  .refine((v) => !v.budget_min || !v.budget_max || Number(v.budget_min) <= Number(v.budget_max), {
    path: ["budget_max"],
    message: "Maximum budget must be at least the minimum.",
  });

type FormValues = z.infer<typeof schema>;

function NewDemandForm() {
  const router = useRouter();
  const { toast } = useToast();
  const crops = useCrops();
  const createDemand = useCreateDemand();
  const [error, setError] = useState<unknown>(null);

  const cropOptions = useMemo(
    () => itemsOf(crops.data).map((crop) => ({ value: crop.id, label: crop.name })),
    [crops.data],
  );

  const form = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: {
      crop_id: "",
      quantity: "",
      unit: "kg",
      quality_grade_min: "",
      max_unit_price: "",
      budget_min: "",
      budget_max: "",
      state: "Kwara",
      lga: "",
      delivery_address: "",
      required_by: "",
      notes: "",
      is_recurring: false,
      recurrence_rule: "",
    },
  });

  const values = form.watch();
  const estimatedBudget =
    Number(values.max_unit_price || 0) > 0 && Number(values.quantity || 0) > 0
      ? Number(values.max_unit_price) * Number(values.quantity)
      : null;

  async function submit(formValues: FormValues) {
    setError(null);
    try {
      const demand = await createDemand.mutateAsync({
        crop_id: formValues.crop_id,
        quantity: Number(formValues.quantity),
        unit: formValues.unit,
        quality_grade_min: formValues.quality_grade_min || undefined,
        max_unit_price: formValues.max_unit_price ? Number(formValues.max_unit_price) : undefined,
        budget_min: formValues.budget_min ? Number(formValues.budget_min) : undefined,
        budget_max: formValues.budget_max ? Number(formValues.budget_max) : undefined,
        state: formValues.state,
        lga: formValues.lga || undefined,
        delivery_address: formValues.delivery_address || undefined,
        required_by: formValues.required_by || undefined,
        notes: formValues.notes || undefined,
        is_recurring: formValues.is_recurring,
        recurrence_rule: formValues.is_recurring ? formValues.recurrence_rule || undefined : undefined,
      });
      toast({ title: "Demand posted", description: `${demand.reference} is now open for matching.`, tone: "success" });
      router.push(`/demand/${demand.id}`);
    } catch (err) {
      setError(err);
      toast({ title: "Could not post the demand", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title="Post a buyer request"
        description="Tell the matching agent what you need. Precise grade, quantity and deadline produce better matches."
        breadcrumbs={[{ href: "/demand", label: "Demand board" }, { label: "New demand" }]}
      />

      <form onSubmit={form.handleSubmit(submit)} noValidate className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Requirement" description="Crop, size and grade." />
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <Select label="Crop" required placeholder="Choose a crop" options={cropOptions} error={form.formState.errors.crop_id?.message} {...form.register("crop_id")} />
            <Input label="Quantity" type="number" min={0} step="0.01" inputMode="decimal" required error={form.formState.errors.quantity?.message} {...form.register("quantity")} />
            <Select label="Unit" required options={UNITS.map((u) => ({ value: u.code, label: u.label }))} error={form.formState.errors.unit?.message} {...form.register("unit")} />
            <Select label="Minimum grade" optional placeholder="Any grade" options={GRADES.map((g) => ({ value: g.value, label: g.label }))} error={form.formState.errors.quality_grade_min?.message} {...form.register("quality_grade_min")} />
            <Input label="Maximum unit price (₦)" type="number" min={0} step="0.01" optional error={form.formState.errors.max_unit_price?.message} {...form.register("max_unit_price")} hint="Quotes above this can still arrive; they will be flagged." />
            <div className="flex items-end">
              <p className="w-full rounded-lg border border-dashed border-line px-3 py-2 text-sm text-muted">
                {estimatedBudget ? <>Budget at max price: <strong className="text-ink">{formatNaira(estimatedBudget)}</strong></> : "Budget estimate appears when quantity and max price are set."}
              </p>
            </div>
            <Input label="Budget minimum (₦)" type="number" min={0} step="0.01" optional error={form.formState.errors.budget_min?.message} {...form.register("budget_min")} />
            <Input label="Budget maximum (₦)" type="number" min={0} step="0.01" optional error={form.formState.errors.budget_max?.message} {...form.register("budget_max")} />
            <Select label="Delivery state" required options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))} error={form.formState.errors.state?.message} {...form.register("state")} />
            <Input label="LGA" optional error={form.formState.errors.lga?.message} {...form.register("lga")} />
            <Input label="Delivery address" optional error={form.formState.errors.delivery_address?.message} {...form.register("delivery_address")} />
            <Input label="Required by" type="date" optional error={form.formState.errors.required_by?.message} {...form.register("required_by")} />
            <div className="sm:col-span-2">
              <Textarea label="Notes" optional maxLength={600} hint="Packaging, delivery window, quality expectations." error={form.formState.errors.notes?.message} {...form.register("notes")} />
            </div>
            <div className="sm:col-span-2 rounded-lg border border-line bg-surface p-3">
              <label className="flex items-center gap-2 text-sm font-medium text-ink">
                <input type="checkbox" className="size-4 accent-forest-600" {...form.register("is_recurring")} />
                This is a recurring requirement
              </label>
              {values.is_recurring ? (
                <div className="mt-2">
                  <Input label="Recurrence rule" placeholder="e.g. weekly, every 2 weeks" error={form.formState.errors.recurrence_rule?.message} {...form.register("recurrence_rule")} />
                </div>
              ) : null}
            </div>
          </CardContent>
        </Card>

        <div className="space-y-4">
          <Card>
            <CardHeader title="Publish" description="The request is created open and immediately matchable." />
            <CardContent className="space-y-3">
              {error ? <ErrorState error={error} title="Could not post the demand" compact /> : null}
              <Button type="submit" fullWidth loading={createDemand.isPending} loadingLabel="Posting…">
                <FilePlus2 className="size-4" aria-hidden="true" /> Post demand
              </Button>
              <Button type="button" variant="outline" fullWidth onClick={() => router.push("/demand")}>
                Cancel
              </Button>
              <p className="text-xs text-muted">
                You can close the request at any time. Matches and quotes are linked to it and remain auditable.
              </p>
            </CardContent>
          </Card>
          <Card>
            <CardHeader title="What happens next" />
            <CardContent>
              <ol className="space-y-2 text-sm text-muted">
                <li className="flex gap-2"><ArrowRight className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" /> Matching agent ranks listings by grade, distance, price and reliability.</li>
                <li className="flex gap-2"><ArrowRight className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" /> Farmers can send quotes against the request.</li>
                <li className="flex gap-2"><ArrowRight className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" /> Accepting a quote creates an order with reserved stock.</li>
              </ol>
            </CardContent>
          </Card>
        </div>
      </form>
    </>
  );
}

export default function NewDemandPage() {
  return (
    <AuthGuard roles={["buyer", "wholesaler", "retailer", "restaurant", "cooperative_manager"]}>
      <NewDemandForm />
    </AuthGuard>
  );
}
