import type { DraggableSyntheticListeners } from "@dnd-kit/core";
import type { KeyboardEvent, PointerEvent, SyntheticEvent, TouchEvent } from "react";

// A portal can bubble through its React row even when it lives in a separate dialog.
export function rowOwnsGesture(event: SyntheticEvent<Element>, allowLink = false): boolean {
  const target = event.target;
  return target instanceof Element && event.currentTarget.contains(target) && !event.defaultPrevented
    && !target.closest("button, input, textarea, select, label, [contenteditable]:not([contenteditable=false]), [data-no-dnd]")
    && (allowLink || !target.closest("a[href]"));
}

export function rowDragListeners(listeners: DraggableSyntheticListeners) {
  if (!listeners) return undefined;
  return {
    ...listeners,
    onKeyDown(event: KeyboardEvent<HTMLElement>) {
      if (event.target === event.currentTarget && !event.defaultPrevented
        && !event.nativeEvent.isComposing && event.nativeEvent.keyCode !== 229) listeners.onKeyDown?.(event);
    },
    onPointerDown(event: PointerEvent<HTMLElement>) {
      if (rowOwnsGesture(event, event.pointerType === "mouse")) listeners.onPointerDown?.(event);
    },
    onTouchStart(event: TouchEvent<HTMLElement>) {
      if (rowOwnsGesture(event)) listeners.onTouchStart?.(event);
    },
  };
}
