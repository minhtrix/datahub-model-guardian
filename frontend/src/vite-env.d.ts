/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Repository the demo verdict is published to, e.g. "owner/repo".
   *  Empty string runs the agent without touching GitHub. */
  readonly VITE_PR_REPO?: string
  /** Head commit of the demo pull request. */
  readonly VITE_PR_SHA?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
