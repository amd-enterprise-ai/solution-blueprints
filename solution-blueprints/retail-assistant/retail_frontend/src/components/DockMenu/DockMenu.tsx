// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef } from "react";
import styles from "./DockMenu.module.css";

interface DockMenuProps {
  open: boolean;
  onClose: () => void;
  onStartOver: () => void;
  onArchitecture: () => void;
}

export function DockMenu({ open, onClose, onStartOver, onArchitecture }: DockMenuProps) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => {
      const target = event.target as HTMLElement;
      if (!ref.current?.contains(target) && !target.closest("[data-menu-button]")) onClose();
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", escape);
    };
  }, [open, onClose]);

  return (
    <div ref={ref} className={`${styles.menu} ${open ? styles.on : ""}`} role='menu'>
      <button type='button' role='menuitem' onClick={onStartOver}>
        <span className={styles.icon}>
          <svg width='19' height='19' viewBox='0 0 19 19' fill='none'>
            <path
              d='M10.0016 12.5017L7.50163 15.0017L10.0016 17.5017M7.50163 15.0017H11.6683C14.89 15.0017 17.5016 12.39 17.5016 9.16836C17.5016 6.84136 16.1391 4.8326 14.1683 3.89638M4.16829 14.4403C2.19751 13.5041 0.834961 11.4954 0.834961 9.16836C0.834961 5.94669 3.44663 3.33502 6.66829 3.33502H10.835M8.33496 5.83502L10.835 3.33502L8.33496 0.835022'
              stroke='currentColor'
              strokeWidth='1.67'
              strokeLinecap='round'
              strokeLinejoin='round'
            />
          </svg>
        </span>
        Start over
      </button>
      <button type='button' role='menuitem' onClick={onArchitecture}>
        <span className={styles.icon}>
          <svg width='19' height='17' viewBox='0 0 19 17' fill='none'>
            <path
              d='M9.16829 6.16836C9.16829 4.30151 9.16829 3.36809 9.53161 2.65505C9.85118 2.02785 10.3611 1.51791 10.9883 1.19833C11.7014 0.835022 12.6348 0.835022 14.5016 0.835022H14.835C15.7684 0.835022 16.2351 0.835022 16.5916 1.01668C16.9052 1.17647 17.1602 1.43143 17.32 1.74504C17.5016 2.10156 17.5016 2.56827 17.5016 3.50169V10.6684C17.5016 11.6018 17.5016 12.0685 17.32 12.425C17.1602 12.7386 16.9052 12.9936 16.5916 13.1534C16.2351 13.335 15.7684 13.335 14.835 13.335H13.6893C12.6457 13.335 12.1239 13.335 11.6503 13.4789C11.231 13.6062 10.8409 13.815 10.5024 14.0932C10.12 14.4075 9.83054 14.8417 9.25167 15.71L9.16829 15.835L9.08492 15.71C8.50605 14.8417 8.21661 14.4075 7.83421 14.0932C7.49568 13.815 7.1056 13.6062 6.6863 13.4789C6.21267 13.335 5.69088 13.335 4.64731 13.335H3.50163C2.56821 13.335 2.1015 13.335 1.74498 13.1534C1.43137 12.9936 1.17641 12.7386 1.01662 12.425C0.834961 12.0685 0.834961 11.6018 0.834961 10.6684V3.50169C0.834961 2.56827 0.834961 2.10156 1.01662 1.74504C1.17641 1.43143 1.43137 1.17647 1.74498 1.01668C2.1015 0.835022 2.56821 0.835022 3.50163 0.835022H3.83496C5.7018 0.835022 6.63522 0.835022 7.34826 1.19833C7.97547 1.51791 8.4854 2.02785 8.80498 2.65505C9.16829 3.36809 9.16829 4.30151 9.16829 6.16836ZM9.16829 15.835V6.16836'
              stroke='currentColor'
              strokeWidth='1.67'
              strokeLinecap='round'
              strokeLinejoin='round'
            />
          </svg>
        </span>
        Architecture
      </button>
    </div>
  );
}
