import type {ReactNode} from "react";

export function WorkflowBasketButton({ready,onClick,children,unavailable}: {
  ready: boolean; onClick: () => void; children: ReactNode; unavailable?: string;
}) {
  return <button type="button" onClick={onClick} disabled={Boolean(unavailable)} title={unavailable}
    className={`mx-auto mt-3 block min-h-12 max-w-full rounded-lg px-8 text-base font-semibold text-white disabled:opacity-50 ${ready ? "bg-green-700 hover:bg-green-800" : "bg-blue-700 hover:bg-blue-800"}`}>{children}</button>;
}
