/**
 * Platform-agnostic fixed-portrait workspace state machine contract (Phase 1 skeleton).
 *
 * Models the single-paper mobile Phase 1 lifecycle:
 *   idle/capture_ready -> crop_rotate_review -> pre_compressing -> uploading -> erasing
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
  NormalizedCropRectDTO,
} from '../contracts/erase-api';
import { createInitialViewportTransform } from '../editor/brush-engine';

export type WorkspacePhase =
  | 'idle'
  | 'capture_ready'
  | 'crop_rotate_review'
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

export interface PendingCropReview {
  readonly imageName: string;
  readonly manualRotationDegrees: 0 | 90 | 180 | 270;
  readonly cropRect: NormalizedCropRectDTO;
}

/** Platform-agnostic crop/rotate review actions (aligned with Android `PortraitWorkspaceIntent`). */
export type WorkspaceCropReviewIntent =
  | { readonly type: 'begin_crop_review'; readonly imageName: string }
  | { readonly type: 'rotate_crop_clockwise_90' }
  | { readonly type: 'update_crop_rect'; readonly cropRect: NormalizedCropRectDTO }
  | { readonly type: 'reset_crop_and_rotation' }
  | { readonly type: 'confirm_crop_and_erase' };

export function rotateClockwise90(
  degrees: 0 | 90 | 180 | 270,
): 0 | 90 | 180 | 270 {
  switch (degrees) {
    case 0:
      return 90;
    case 90:
      return 180;
    case 180:
      return 270;
    case 270:
      return 0;
  }
}

export interface EraseWorkspaceState {
  readonly phase: WorkspacePhase;
  /** Phase 1 locks this to `'raw_erase'`; reserved for Phase 2 mode selector. */
  readonly selectedMode: EraseMode;
  readonly uploadConstraints: ClientUploadConstraintsDTO | null;
  readonly pendingCropReview: PendingCropReview | null;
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
    pendingCropReview: null,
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
