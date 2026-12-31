import { Suspense } from "react";

import ApplicationClient from "./application-client";

export default function ApplicationPage() {
  return (
    <Suspense fallback={<p className="text-sm text-slate-600">Loading the application...</p>}>
      <ApplicationClient />
    </Suspense>
  );
}
