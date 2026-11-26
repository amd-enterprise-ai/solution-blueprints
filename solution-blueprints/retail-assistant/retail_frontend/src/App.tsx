// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { ArchitectureModal } from "@/components/ArchitectureModal/ArchitectureModal";
import { Cart } from "@/components/Cart/Cart";
import { Dock } from "@/components/Dock/Dock";
import { IntroModal } from "@/components/IntroModal/IntroModal";
import { OrderScreen } from "@/components/OrderScreen/OrderScreen";
import { ProductModal } from "@/components/ProductModal/ProductModal";
import { Storefront } from "@/components/Storefront/Storefront";
import { SessionProvider, useSession } from "@/state/SessionContext";
import styles from "./App.module.css";

function Stage() {
  const { state, closePdp } = useSession();

  return (
    <div className={styles.stage}>
      <Storefront />

      {state.pdp && <div className={styles.scrim} onClick={closePdp} />}
      <ProductModal />

      <Cart />
      <Dock />

      <OrderScreen />
      <IntroModal />
      <ArchitectureModal />
    </div>
  );
}

export default function App() {
  return (
    <SessionProvider>
      <Stage />
    </SessionProvider>
  );
}
