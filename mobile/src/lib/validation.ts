/**
 * zod schemas for the forms. They are the same rules the API enforces
 * (app/schemas/listings.py::ListingCreate) so an offline draft that validates
 * here is accepted by the server, and the farmer gets the error in the field
 * instead of after a failed upload.
 */
import { z } from "zod";

const dateString = z
  .string()
  .trim()
  .regex(/^\d{4}-\d{2}-\d{2}$/, "Use YYYY-MM-DD")
  .refine((value) => {
    const date = new Date(`${value}T00:00:00Z`);
    return !Number.isNaN(date.getTime());
  }, "Not a real date");

export const listingFormSchema = z
  .object({
    cropId: z.string().min(1, "Choose a crop"),
    cropName: z.string().optional().default(""),
    variety: z.string().trim().max(80, "Too long").optional().default(""),
    quantity: z
      .string()
      .trim()
      .min(1, "Enter the quantity")
      .refine((value) => Number(value) > 0, "Must be greater than zero")
      .refine((value) => Number(value) <= 1_000_000, "That is too large"),
    unit: z.string().min(1).max(20).default("kg"),
    grade: z
      .string()
      .trim()
      .regex(/^[A-Da-d]?$/, "Grade is A, B, C or D")
      .optional()
      .default(""),
    unitPrice: z
      .string()
      .trim()
      .refine((value) => value === "" || (Number(value) >= 0 && Number.isFinite(Number(value))), "Enter 0 or more"),
    harvestDate: z.union([dateString, z.literal("")]).optional().default(""),
    availableFrom: z.union([dateString, z.literal("")]).optional().default(""),
    availableUntil: z.union([dateString, z.literal("")]).optional().default(""),
    notes: z.string().max(2000, "Keep notes under 2000 characters").optional().default(""),
    latitude: z.number().min(-90).max(90).nullable().optional(),
    longitude: z.number().min(-180).max(180).nullable().optional(),
    state: z.string().max(60).optional().default(""),
    lga: z.string().max(80).optional().default(""),
    publish: z.boolean().default(true),
  })
  .refine(
    (value) => !value.availableFrom || !value.availableUntil || value.availableUntil >= value.availableFrom,
    { message: "The last available date must be after the first", path: ["availableUntil"] },
  );

export type ListingFormValues = z.infer<typeof listingFormSchema>;

export const loginSchema = z.object({
  identifier: z.string().trim().min(3, "Enter your email or phone number"),
  password: z.string().min(1, "Enter your password"),
});

/** First error per field, shaped for inline form errors. */
export function fieldErrors(error: z.ZodError): Record<string, string> {
  const out: Record<string, string> = {};
  for (const issue of error.issues) {
    const key = issue.path.join(".") || "form";
    if (!out[key]) out[key] = issue.message;
  }
  return out;
}
