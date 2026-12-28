import { WORDMARK_PATH } from "@/components/brandWordmark";
import { cn } from "@/lib/utils";

/* Wordmark box, in wordmark units (see brandWordmark.ts): 200 units of gap on
   the left, as wide as the mark beside it, and 1268 tall so the 710-unit caps
   sit centred at 56% of the mark's height. */
const WORDMARK_VIEWBOX = "-175 -989 8274 1268";

// Reusable AfriVoiceAgents lockup: the square mark next to the wordmark
// (outlined in Geist Bold, brandWordmark.ts). Theme-aware by default: the
// wordmark takes the theme's foreground colour. Pass `inverse` to force the
// cream wordmark on an always-dark surface (e.g. the auth brand panel). Pass
// `mark` to render only the square mark (e.g. the app sidebar header). Height
// is controlled by the caller via className (e.g. "h-7"); width stays auto so
// the artwork keeps its aspect ratio.
export function BrandLogo({
  className,
  inverse = false,
  mark = false,
}: {
  className?: string;
  inverse?: boolean;
  mark?: boolean;
}) {
  if (mark) {
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img src="/afrivoiceagents-mark.jpg" alt="AfriVoiceAgents" className={cn("aspect-square w-auto select-none", className)} />
    );
  }
  return (
    <span role="img" aria-label="AfriVoiceAgents" className={cn("flex w-fit items-center", className)}>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src="/afrivoiceagents-mark.jpg" alt="" className="h-full w-auto shrink-0 select-none" />
      <svg viewBox={WORDMARK_VIEWBOX} aria-hidden="true" className={cn("h-full w-auto select-none", inverse ? "text-[#F8F3EF]" : "text-foreground")}>
        <path fill="currentColor" d={WORDMARK_PATH} />
      </svg>
    </span>
  );
}
