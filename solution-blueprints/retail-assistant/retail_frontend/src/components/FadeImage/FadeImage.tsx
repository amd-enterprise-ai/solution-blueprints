// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState } from "react";
import type { ImgHTMLAttributes, SyntheticEvent } from "react";
import styles from "./FadeImage.module.css";

type FadeImageProps = ImgHTMLAttributes<HTMLImageElement>;

export function FadeImage({ className, onLoad, ...rest }: FadeImageProps) {
  const ref = useRef<HTMLImageElement>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    const image = ref.current;
    if (!image) return;
    setLoaded(image.complete && image.naturalWidth > 0);
  }, [rest.src]);

  const handleLoad = (event: SyntheticEvent<HTMLImageElement>) => {
    setLoaded(true);
    onLoad?.(event);
  };

  return (
    <img
      {...rest}
      ref={ref}
      onLoad={handleLoad}
      className={[styles.image, loaded ? styles.loaded : "", className].filter(Boolean).join(" ")}
    />
  );
}
