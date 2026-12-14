import { redirect } from "next/navigation";

/** Legacy route kept so links shared before the dashboard routes moved still work. */
export default function LegacyDashboardRedirect() {
  redirect("/cooperative");
}
