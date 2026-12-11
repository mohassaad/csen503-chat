// A native <dialog> shown as a modal: Escape and the backdrop close it, focus stays inside.

import { useEffect, useRef } from 'react';

export default function Modal({ title, onClose, children }) {
  const ref = useRef(null);

  // Unmounting removes the element, which also closes it; calling close() here would fire onClose.
  useEffect(() => {
    if (!ref.current.open) ref.current.showModal();
  }, []);

  return (
    <dialog
      ref={ref}
      className="modal"
      onClose={onClose}
      onClick={(e) => e.target === ref.current && onClose()} // click on the backdrop
    >
      <h3>{title}</h3>
      {children}
    </dialog>
  );
}
