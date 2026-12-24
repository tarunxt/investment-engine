/** Shared basket loading status; the decorative spinner respects reduced-motion preferences. */
export function ZerodhaBasketLoading({ label = "Preparing Zerodha Basket" }: {label?: string}) {
  return (
    <div role="status" aria-live="polite" aria-atomic="true" className="flex justify-center py-16 text-blue-600">
      <div className="relative min-h-[68px] max-w-full pl-[27.5px] pt-[11px] text-left">
        <span aria-hidden="true" className="absolute inset-y-0 left-0 w-[3px] bg-current" />
        <span className="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3">
          <span aria-hidden="true" className="size-[24px] shrink-0 rounded-full border-[3px] border-current border-r-transparent motion-safe:animate-spin" />
          <span className="min-w-0 text-[clamp(18px,4.5vw,29px)] font-normal leading-[35px]">{label}</span>
          <span aria-hidden="true" className="col-start-2 mt-[14px] flex h-1 gap-[7px] pl-[0.5px]">
            <span className="size-1 rounded-full bg-current" />
            <span className="size-1 rounded-full bg-current opacity-[0.55]" />
            <span className="size-1 rounded-full bg-current opacity-25" />
          </span>
        </span>
      </div>
    </div>
  );
}
