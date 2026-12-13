// The panel <-> worker contract, declared once: src/panel.ts and src/worker.ts both read it.
import type { Board } from './board'

/** The board, or why there is none: no repo chosen yet, or GitHub could not be read. */
export type BoardAnswer =
  | ({ state: 'ok' } & Board)
  | { state: 'no-repo' }
  | { state: 'error'; repo: string; message: string }

declare module 'orca' {
  interface PluginRequests {
    /** The board of the chosen repo; `force` skips the worker's short cache. */
    'board.get': { input: { force?: boolean }; output: BoardAnswer }
    /** Chooses the repo to follow (`owner/name`) and answers its board. */
    'repo.set': { input: { repo: string }; output: BoardAnswer }
  }
  interface PluginPanelEvents {
    /** Posted to every open panel when a refresh finds the board changed. */
    'board.changed': BoardAnswer
  }
}
