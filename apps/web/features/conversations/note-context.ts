import { createContext } from "react";
/** Only maps references within the originating message. It never resolves another document. */
export const NoteAliasContext = createContext<
  Readonly<Record<string, number>> | undefined
>(undefined);
