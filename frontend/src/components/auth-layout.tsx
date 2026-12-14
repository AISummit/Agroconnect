import Link from "next/link";
import { Sprout } from "lucide-react";
import { DEMO_MODE } from "@/lib/constants";

export function AuthLayout({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string;
  subtitle: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
}) {
  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[0.95fr_1.05fr]">
      <div className="field-texture relative hidden flex-col justify-between p-10 text-white lg:flex">
        <Link href="/" className="flex items-center gap-2" aria-label="AGROCONNECT AI home">
          <span className="flex size-10 items-center justify-center rounded-lg bg-white/15" aria-hidden="true">
            <Sprout className="size-6" />
          </span>
          <span className="leading-tight">
            <span className="block font-display text-lg font-semibold tracking-wide">AGROCONNECT</span>
            <span className="block text-[0.65rem] font-semibold uppercase tracking-[0.22em] text-forest-200">AI</span>
          </span>
        </Link>
        <div className="max-w-md">
          <p className="text-xs font-bold uppercase tracking-[0.22em] text-forest-200">Kwara State · Nigeria</p>
          <h2 className="mt-3 font-display text-3xl font-semibold leading-tight">
            Sell what you grow. Buy what you need. Waste less of both.
          </h2>
          <ul className="mt-6 space-y-3 text-sm text-forest-50/90">
            <li>Real listings, real demand, explainable matches.</li>
            <li>Prices with a source, an observation time and a confidence score.</li>
            <li>Verified rescues only after a delivery is confirmed.</li>
            <li>Voice listings in English, Yorùbá, Hausa and Igbo.</li>
          </ul>
        </div>
        <p className="text-xs text-forest-100/70">
          {DEMO_MODE
            ? "Demo mode is on: seeded accounts and clearly labelled demo market data."
            : "Every figure in the product is traceable to a record."}
        </p>
      </div>
      <div className="flex min-h-screen flex-col justify-center px-4 py-10 sm:px-8">
        <div className="mx-auto w-full max-w-md">
          <div className="mb-6 flex items-center justify-between lg:hidden">
            <Link href="/" className="flex items-center gap-2" aria-label="AGROCONNECT AI home">
              <span className="flex size-9 items-center justify-center rounded-lg bg-primary text-primary-ink" aria-hidden="true">
                <Sprout className="size-5" />
              </span>
              <span className="font-display text-base font-semibold">AGROCONNECT AI</span>
            </Link>
          </div>
          <h1 className="font-display text-3xl font-semibold text-ink">{title}</h1>
          <p className="mt-1 text-sm text-muted">{subtitle}</p>
          <div className="mt-6">{children}</div>
          {footer ? <div className="mt-6 text-sm text-muted">{footer}</div> : null}
        </div>
      </div>
    </div>
  );
}
