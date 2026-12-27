/**
 * Platform-agnostic fixed-portrait workspace state machine contract (Phase 1 skeleton).
 *
 * Models the single-paper mobile Phase 1 lifecycle:
 *   idle/capture_ready -> pre_compressing -> uploading -> erasing
 *   (or recovering_task after backgrounding) -> fallback_editing -> exporting
 *
 * Notice: No user auth, payment, or Phase 2 dual-mode UI state is included here.
 * `selectedMode` defaults to `'raw_erase'` and acts as the Phase 2 seam.
 */

import type {
  ComparisonMode,
  ExportTarget,
  FallbackCanvasDocument,
  GestureArbitrationMode,
  PortraitBottomBarTab,
  SafeAreaInsets,
  ViewportTransform,
} from '../contracts/canvas-fallback';
import type {
  ApiErrorDTO,
  ClientUploadConstraintsDTO,
  EraseMode,
  EraseResponseDTO,
} from '../contracts/erase-api';
import { createInitialViewportTransform } from '../editor/brush-engine';

export type WorkspacePhase =
  | 'idle'
  | 'capture_ready'
  | 'pre_compressing'
  | 'uploading'
  | 'erasing'
  | 'recovering_task'
  | 'fallback_editing'
  | 'exporting'
  | 'error';

/** Single-hand fixed-portrait layout & editor interaction state. */
export interface PortraitLayoutState {
  readonly orientationLocked: 'portrait';
  readonly activeBottomTab: PortraitBottomBarTab;
  readonly safeAreaInsets: SafeAreaInsets;
  readonly comparisonMode: ComparisonMode;
  readonly isComparingOriginal: boolean;
  readonly viewport: ViewportTransform;
  readonly gestureMode: GestureArbitrationMode;
  readonly lastExportTarget: ExportTarget | null;
}

/** Mobile foreground/background lifecycle recovery state for weak-network uploads. */
export interface BackgroundRecoveryState {
  readonly pendingTaskId: string | null;
  readonly appInBackground: boolean;
  readonly needsRecoveryPoll: boolean;
  readonly lastSubmittedAtMs: number | null;
}

export interface EraseWorkspaceState {
  readonly phase: WorkspacePhase;
  /** Phase 1 locks this to `'raw_erase'`; reserved for Phase 2 mode selector. */
  readonly selectedMode: EraseMode;
  readonly uploadConstraints: ClientUploadConstraintsDTO | null;
  readonly lastResponse: EraseResponseDTO | null;
  readonly canvasDocument: FallbackCanvasDocument | null;
  readonly portraitLayout: PortraitLayoutState;
  readonly recovery: BackgroundRecoveryState;
  readonly error: ApiErrorDTO | null;
}

export function createInitialWorkspaceState(): EraseWorkspaceState {
  return {
    phase: 'idle',
    selectedMode: 'raw_erase',
    uploadConstraints: null,
    lastResponse: null,
    canvasDocument: null,
    portraitLayout: {
      orientationLocked: 'portrait',
      activeBottomTab: 'manual_erase',
      safeAreaInsets: { top: 0, bottom: 0, left: 0, right: 0 },
      comparisonMode: 'hold_to_compare',
      isComparingOriginal: false,
      viewport: createInitialViewportTransform(),
      gestureMode: 'idle',
      lastExportTarget: null,
    },
    recovery: {
      pendingTaskId: null,
      appInBackground: false,
      needsRecoveryPoll: false,
      lastSubmittedAtMs: null,
    },
    error: null,
  };
}

/**
 * Helper converting backend `EraseResponseDTO` into the initial three-layer
 * `FallbackCanvasDocument` for Manual Brush Fallback editing.
 */
export function buildFallbackCanvasDocument(
  response: EraseResponseDTO,
): FallbackCanvasDocument {
  return {
    taskId: response.task_id,
    coordinateSpace: response.fallback.coordinate_space,
    erasedBaseImageUrl: response.fallback.erased_image_url,
    restoreSourceImageUrl: response.fallback.restore_source_image_url,
    layers: [
      { id: 'restore_source', visible: false, opacity: 1, locked: true },
      { id: 'erased_base', visible: true, opacity: 1, locked: true },
      { id: 'manual_patch', visible: true, opacity: 1, locked: false },
    ],
    strokes: [],
  };
}
