/**
 * Platform-agnostic data contracts for the Fixed-Portrait Manual Brush Fallback editor.
 *
 * Addresses field-tested TextIn pain point #2 (docs/kb/02-vendor-evaluation-textin.md):
 * Neat pencil digits or faint gridline ghosts (~5-15% edge cases) require fast
 * local touch-up via:
 *   1. `manual_erase`     — cover missed handwriting with paper background fill;
 *   2. `restore_original` — paint back accidentally erased print/diagrams by
 *                           sampling pixels from the aligned `restoreSourceLayer`
 *                           (the preprocessed canonical image).
 *
 * Designed with zero browser DOM dependencies so Android (Kotlin/Skia) and
 * cross-platform TypeScript consumers share an identical mathematical & state contract.
 */

import type { BrushToolKind, CoordinateSpaceDTO } from './erase-api';

export type EraseFillStrategy = 'paper_white' | 'sampled_paper_bg';

/**
 * Fixed-portrait comparison strategies.
 * Side-by-side split view is intentionally excluded because narrow portrait
 * phone screens cannot display two readable exam pages simultaneously.
 */
export type ComparisonMode = 'hold_to_compare' | 'toggle';

/**
 * Multi-touch arbitration state separating single-finger brush painting from
 * two-finger pinch-zoom/pan navigation on touch screens.
 */
export type GestureArbitrationMode =
  | 'idle'
  | 'single_finger_brush'
  | 'two_finger_pan_zoom'
  | 'hold_compare';

/** Single-hand bottom thumb-zone tabs for fixed-portrait mobile layout. */
export type PortraitBottomBarTab =
  | 'manual_erase'
  | 'restore_original'
  | 'compare'
  | 'export';

/** Platform-agnostic export destinations (mapped on Android to MediaStore/Share/PrintManager). */
export type ExportTarget = 'system_gallery' | 'system_share' | 'system_print';

export interface SafeAreaInsets {
  readonly top: number;
  readonly bottom: number;
  readonly left: number;
  readonly right: number;
}

export interface ScreenPoint {
  /** X coordinate in viewport/surface pixel space. */
  readonly x: number;
  /** Y coordinate in viewport/surface pixel space. */
  readonly y: number;
}

/**
 * 2D affine viewport transform mapping CanonicalCoordinateSpace <-> portrait screen space:
 *   screen.x = canonical.x * scale + offsetX
 *   screen.y = canonical.y * scale + offsetY
 */
export interface ViewportTransform {
  readonly scale: number;
  readonly offsetX: number;
  readonly offsetY: number;
  readonly minScale: number;
  readonly maxScale: number;
}

/** Bidirectional coordinate converter between portrait screen & canonical image pixels. */
export interface CoordinateTransformer {
  screenToCanonical(point: ScreenPoint, transform: ViewportTransform): StrokePoint;
  canonicalToScreen(point: StrokePoint, transform: ViewportTransform): ScreenPoint;
}

/** Platform-agnostic rendering surface descriptor (replaces browser `HTMLCanvasElement`). */
export interface CanvasSurface {
  readonly surfaceId: string;
  readonly viewportWidth: number;
  readonly viewportHeight: number;
  readonly pixelDensity: number;
}

export interface BrushConfig {
  readonly tool: BrushToolKind;
  /** Brush diameter in canonical image pixels. */
  readonly sizePx: number;
  /** Edge softness in [0, 1], where 1.0 is a hard circular brush. */
  readonly hardness: number;
  /** Opacity in [0, 1]. */
  readonly opacity: number;
  /** Fill strategy used when `tool === 'manual_erase'`. */
  readonly eraseFillStrategy: EraseFillStrategy;
  /** Fallback hex color when `eraseFillStrategy === 'paper_white'`. */
  readonly fillColorHex: string;
}

export interface StrokePoint {
  /** X coordinate in canonical image pixel space [0, coordinateSpace.width]. */
  readonly x: number;
  /** Y coordinate in canonical image pixel space [0, coordinateSpace.height]. */
  readonly y: number;
  /** Optional stylus/touch pressure in [0, 1]. */
  readonly pressure?: number;
}

export interface BrushStroke {
  readonly id: string;
  readonly tool: BrushToolKind;
  readonly config: BrushConfig;
  readonly points: readonly StrokePoint[];
  readonly createdAtMs: number;
}

export type CanvasLayerId = 'restore_source' | 'erased_base' | 'manual_patch';

export interface CanvasLayerDescriptor {
  readonly id: CanvasLayerId;
  readonly visible: boolean;
  readonly opacity: number;
  readonly locked: boolean;
}

/**
 * Three-layer Canvas document model:
 *   - Layer 0 (`restoreSourceImageUrl`): aligned preprocessed original (sampling source)
 *   - Layer 1 (`erasedBaseImageUrl`):    TextIn erased image (default visible base)
 *   - Layer 2 (`strokes`):               ordered manual erase / local restore strokes
 */
export interface FallbackCanvasDocument {
  readonly taskId: string;
  readonly coordinateSpace: CoordinateSpaceDTO;
  readonly erasedBaseImageUrl: string;
  readonly restoreSourceImageUrl: string;
  readonly layers: readonly [
    CanvasLayerDescriptor,
    CanvasLayerDescriptor,
    CanvasLayerDescriptor,
  ];
  readonly strokes: readonly BrushStroke[];
}

export interface StrokeHistoryState {
  readonly appliedStrokes: readonly BrushStroke[];
  readonly undoneStrokes: readonly BrushStroke[];
  readonly canUndo: boolean;
  readonly canRedo: boolean;
}

export interface ExportCompositeOptions {
  readonly mimeType: 'image/png' | 'image/jpeg';
  readonly quality?: number;
}

/** Platform-agnostic binary image output (replaces browser `Blob`). */
export interface ExportedAsset {
  readonly bytes: Uint8Array;
  readonly mimeType: 'image/png' | 'image/jpeg';
  readonly width: number;
  readonly height: number;
  readonly suggestedFilename: string;
}

/** Platform export port abstraction (Android: MediaStore / ShareSheet / PrintManager). */
export interface PaperExportPort {
  exportToTarget(asset: ExportedAsset, target: ExportTarget): Promise<void>;
}
