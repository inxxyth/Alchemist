import { resolveLocale } from "../../../i18n/i18n";
import { awT, formatFileSize } from "./copy";
import type {
  Locale,
  UploadFileLike,
  UploadValidation,
} from "./types";

export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
export const UPLOAD_ACCEPT =
  ".pdf,.jpg,.jpeg,.png,.heic,.heif,application/pdf,image/jpeg,image/png,image/heic,image/heif";

const ALLOWED_EXTENSIONS = new Set([
  "pdf",
  "jpg",
  "jpeg",
  "png",
  "heic",
  "heif",
]);
const ALLOWED_MIME_TYPES = new Set([
  "application/pdf",
  "image/jpeg",
  "image/jpg",
  "image/png",
  "image/heic",
  "image/heif",
]);
const GENERIC_MIME_TYPES = new Set(["", "application/octet-stream"]);

export function sanitizeUploadName(name: string): string {
  const base = (name ?? "").split(/[\\/]/).pop() ?? "";
  const cleaned = base
    .replace(/[\u0000-\u001f\u007f]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return cleaned.slice(0, 160);
}

function extensionOf(name: string): string {
  const idx = name.lastIndexOf(".");
  if (idx <= 0 || idx === name.length - 1) return "";
  return name.slice(idx + 1).trim().toLowerCase();
}

function kindLabel(ext: string, locale: Locale): string {
  if (ext === "pdf") return awT("uploadKindPdf", locale);
  if (["jpg", "jpeg", "png", "heic", "heif"].includes(ext)) {
    return awT("uploadKindImage", locale);
  }
  return awT("uploadKindUnknown", locale);
}

export function validateUpload(
  file: UploadFileLike,
  locale: Locale,
): UploadValidation {
  const loc = resolveLocale(locale);
  const safeName = sanitizeUploadName(file?.name ?? "");
  const size = typeof file?.size === "number" && Number.isFinite(file.size)
    ? file.size
    : 0;
  const mime = (file?.type ?? "").trim().toLowerCase();
  const ext = extensionOf(safeName);
  const piiWarning = awT("uploadPiiWarning", loc);
  const base = {
    name: safeName || awT("uploadKindUnknown", loc),
    sizeLabel: formatFileSize(size),
    kindLabel: kindLabel(ext, loc),
    piiWarning,
  };

  if (!Number.isFinite(file?.size) || size <= 0) {
    return {
      ...base,
      ok: false,
      code: "EMPTY",
      message: awT("uploadEmpty", loc),
    };
  }
  if (size > MAX_UPLOAD_BYTES) {
    return {
      ...base,
      ok: false,
      code: "TOO_LARGE",
      message: awT("uploadTooLarge", loc),
    };
  }
  const mimeOk = GENERIC_MIME_TYPES.has(mime) || ALLOWED_MIME_TYPES.has(mime);
  const extOk = ext !== "" && ALLOWED_EXTENSIONS.has(ext);
  const typeOk = mimeOk && (ext !== "" ? extOk : ALLOWED_MIME_TYPES.has(mime));
  if (!typeOk) {
    return {
      ...base,
      ok: false,
      code: "UNSUPPORTED_TYPE",
      message: awT("uploadInvalidType", loc),
    };
  }
  return {
    ...base,
    ok: true,
    code: "READY",
    message: awT("uploadReady", loc),
  };
}

export function validateUploads(
  files: readonly UploadFileLike[],
  locale: Locale,
): UploadValidation[] {
  return files.map((file) => validateUpload(file, locale));
}

export function uploadAvailabilityMessage(locale: Locale): string {
  return awT("uploadUnavailable", resolveLocale(locale));
}
