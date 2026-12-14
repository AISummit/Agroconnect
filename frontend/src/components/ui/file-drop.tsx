"use client";

import { useId, useRef, useState } from "react";
import { ImagePlus, Upload, X } from "lucide-react";
import { cn } from "@/lib/utils";

export function FileDrop({
  label,
  hint,
  accept = "image/jpeg,image/png,image/webp",
  multiple = false,
  maxSizeMb = 5,
  files,
  onFilesChange,
  disabled,
}: {
  label: string;
  hint?: string;
  accept?: string;
  multiple?: boolean;
  maxSizeMb?: number;
  files: File[];
  onFilesChange: (files: File[]) => void;
  disabled?: boolean;
}) {
  const inputId = useId();
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  function addFiles(incoming: FileList | null) {
    if (!incoming) return;
    setError(null);
    const next = multiple ? [...files] : [];
    for (const file of Array.from(incoming)) {
      if (file.size > maxSizeMb * 1024 * 1024) {
        setError(`${file.name} is larger than ${maxSizeMb} MB.`);
        continue;
      }
      if (accept && !accept.split(",").some((t) => file.type === t.trim())) {
        setError(`${file.name} is not an accepted file type.`);
        continue;
      }
      next.push(file);
    }
    onFilesChange(multiple ? next : next.slice(-1));
  }

  return (
    <div>
      <p className="mb-1.5 text-sm font-semibold text-ink">{label}</p>
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          addFiles(e.dataTransfer.files);
        }}
        className={cn(
          "rounded-xl border-2 border-dashed px-4 py-6 text-center transition-colors",
          dragging ? "border-primary bg-forest-50" : "border-line bg-surface-elevated",
          disabled && "opacity-60",
        )}
      >
        <input
          ref={inputRef}
          id={inputId}
          type="file"
          accept={accept}
          multiple={multiple}
          disabled={disabled}
          className="sr-only"
          onChange={(e) => addFiles(e.target.files)}
        />
        <ImagePlus className="mx-auto size-7 text-primary" aria-hidden="true" />
        <p className="mt-2 text-sm text-ink">
          <label htmlFor={inputId} className="cursor-pointer font-semibold text-primary underline">
            Choose {multiple ? "photos" : "a photo"}
          </label>{" "}
          or drag and drop
        </p>
        <p className="mt-1 text-xs text-muted">{hint ?? `JPEG, PNG or WebP up to ${maxSizeMb} MB.`}</p>
      </div>
      {error ? (
        <p role="alert" className="mt-1 text-sm font-medium text-danger">
          {error}
        </p>
      ) : null}
      {files.length > 0 ? (
        <ul className="mt-3 flex flex-wrap gap-2">
          {files.map((file, index) => (
            <li key={`${file.name}-${index}`} className="flex items-center gap-2 rounded-lg border border-line bg-surface-sunken px-2.5 py-1.5 text-sm">
              <Upload className="size-3.5 text-muted" aria-hidden="true" />
              <span className="max-w-40 truncate">{file.name}</span>
              <button
                type="button"
                aria-label={`Remove ${file.name}`}
                onClick={() => onFilesChange(files.filter((_, i) => i !== index))}
                className="rounded p-0.5 text-muted hover:text-danger"
              >
                <X className="size-3.5" aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
