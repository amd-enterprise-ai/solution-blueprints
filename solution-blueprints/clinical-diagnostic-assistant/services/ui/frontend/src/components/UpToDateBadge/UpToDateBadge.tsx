// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import styles from "./UpToDateBadge.module.css";

interface UpToDateBadgeProps {
  diagnosisName: string;
}

// UpToDate's own circular mark, embedded inline (no asset pipeline exists in this
// project yet, and a single ~1KB icon doesn't warrant introducing one).
const UPTODATE_ICON =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABsAAAAbCAYAAACN1PRVAAAD4UlEQVR4AbTUb2wTZRwH8N/z3HW3tXQjrSyFUVxdt4WuMtRRZXVbiK12GkxEDPrCTCRoMDEaRLNpSBodjGRsIr7AIWo0MVlGUHzj/BMjsIbglDLGVli2dRBLkK3rxobr6q73+DwHZWXPRiBpr/e53v3u7vd9nvZaDHe5rNp/tuKJg93b3V/0Nj35Vc8h16Gz9es+73nN7PUtu8sWcMcw6+5TNvsn/j/WHjgjl6/QndjyqKlpc9mS7a88nLvl1TVLP9jqyG0pNOeEoK7DR20GL7ljv3lPFr93QW/bd7p9qTGr9z6t6JBEQVhw9AQQfTmpLyHm80PdiaqFruXCLM1/OvT3R0O5Oo1HwGih++avIygFQL9DXUcDvEC4Ad4WVrTXX7uh+Pip522Hs5+ytkIyR95psCw+z9lg80FNaeOs1Y2oZnVjrd251w/vdpogabkVVtTclWfQ4Q8tOUPInB2EuXSaf0EvjXNMiyagyNjNMelCq0ATq03Kmn1AJEH5JVPEmuSTKdh/C2o7PIk+6sysjZ3rDVkaW6KY0ncETYnvTw3TZggfI0RSmnGrGQIbFPjc7Bhb3+yXcjLFAnaQNoi8yHpjbeHk66ZFGbBEq1EJQilMxx/nWDsCoN3zA0fXex1EsYZTYnLA+pUG1dPFxpet+/slXGzMcj1nN0LCGnM+PLbCzDH6giAd/YtjuDIEefo+jogiMDkdV03NxLFIrj+C6e82h00x3fCMYsFYxPp0B6n9MTFjRVYm1YN0bxT0N54hcDXdOay/LKMePDAc/f5oYBQSgpErcGk8zLlcvhzCL9k4Q9YxuDYd4uilIGgzsErSIFm5rL+Au4P679q6R2Jt58LAnBxqga7QR5zOhzLh3EbgXF08DOPRECcun4Ef+8ZUP/eNHRn4tDCGgW7oNFup9K0Efcaaq39XIJBdAERmhZQjcBz2VBxjfW+E1Vf1A4FvWSHlCHjh5nIjjB1I8R10dv1sN2UI+ToxK9ZzNsy7LgyYPNM7Uhbr+qcc5hqessBAxM6JyvmAkJETGC0Jwqh2KwtJmA1jFfpx/npxU8nhwLZBCpIFhqvg2MVnOT8N7oT3f9s31zdHBrathINlMx6PJ9/tdi9j7W8PY5V65yAQspbutlEKdQ8rGacX74DdFTXgtf/ncrkeVBRlI8bYVF1dnc2H0auhoXKE3rAJEH6APjjNVJCV50domZykA3wDMrR59L4mWlBXQkgmFaaBy1lh/jB2htnlvAQNFe9QBefD0cqxqLxzIqa0TMTk1msxpTkyFX97MDJJAyqddIAHwFs2xW5LMBgMfrrfJQhCX3t7+8T/AAAA//8zcMniAAAABklEQVQDAJf25hul/SCXAAAAAElFTkSuQmCC";

/**
 * Links out to UpToDate's search results for this diagnosis. Kept on its own
 * light chip (rather than the app's dark surface colors) so the brand's icon
 * and wordmark colors read correctly regardless of the app's dark theme.
 */
export function UpToDateBadge({ diagnosisName }: UpToDateBadgeProps) {
  const href = `https://www.uptodate.com/contents/search?search=${encodeURIComponent(diagnosisName)}`;

  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className={styles.badge}
      title={`Search "${diagnosisName}" on UpToDate`}
    >
      <img src={UPTODATE_ICON} alt="" width={12} height={12} className={styles.icon} />
      <span className={styles.wordmark}>UpToDate</span>
    </a>
  );
}
