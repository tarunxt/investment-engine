"use client";

import type {ReactNode} from "react";
import {Dialog} from "radix-ui";

export default function DashboardDetailDialog({title, description, children, overlay, panel, closeClass, onClose, trigger}: {
  title: string; description: string; children?: ReactNode;
  overlay: string; panel: string; closeClass: string;
  onClose: () => void; trigger: HTMLElement | null;
}) {
  return <Dialog.Root open onOpenChange={open => { if (!open) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className={overlay}/>
      <Dialog.Content className={panel} onCloseAutoFocus={event => {
        if (trigger?.isConnected) { event.preventDefault(); trigger.focus(); }
      }}>
        <Dialog.Title className="font-semibold">{title}</Dialog.Title>
        <Dialog.Description className="my-3 text-sm">{description}</Dialog.Description>
        {children}
        <Dialog.Close className={closeClass}>Close</Dialog.Close>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
