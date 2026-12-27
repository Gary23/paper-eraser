/**
 * Platform-agnostic Manual Brush Fallback engine contract and skeleton controller.
 *
 * Manages pointer/touch stroke capture, tool switching (`manual_erase` vs
 * `restore_original`), fixed-portrait viewport transform (screen <-> canonical
 * pixel mapping), single-finger brush vs two-finger pinch/pan gesture arbitration,
 * and undo/redo history in CanonicalCoordinateSpace.
 */

import type {
  BrushConfig,
  BrushStroke,
  CoordinateTransformer,
  FallbackCanvasDocument,
  GestureArbitrationMode,
  ScreenPoint,
  StrokeHistoryState,
  StrokePoint,
  ViewportTransform,
} from '../contracts/canvas-fallback';
import type { BrushToolKind } from '../contracts/erase-api';

export interface BrushEngineController extends CoordinateTransformer {
  loadDocument(doc: FallbackCanvasDocument): void;
  setActiveTool(tool: BrushToolKind): void;
  updateBrushConfig(patch: Partial<BrushConfig>): void;
  getViewportTransform(): ViewportTransform;
  setViewportTransform(transform: ViewportTransform): void;
  getGestureMode(): GestureArbitrationMode;
  setGestureMode(mode: GestureArbitrationMode): void;
  beginStroke(point: StrokePoint): BrushStroke;
  appendStrokePoint(point: StrokePoint): void;
  endStroke(): BrushStroke | null;
  undo(): StrokeHistoryState;
  redo(): StrokeHistoryState;
  resetAllStrokes(): StrokeHistoryState;
  getHistoryState(): StrokeHistoryState;
}

export const DEFAULT_BRUSH_CONFIG: BrushConfig = {
  tool: 'manual_erase',
  sizePx: 28,
  hardness: 0.85,
  opacity: 1.0,
  eraseFillStrategy: 'sampled_paper_bg',
  fillColorHex: '#FFFFFF',
};

export function createInitialViewportTransform(): ViewportTransform {
  return {
    scale: 1.0,
    offsetX: 0,
    offsetY: 0,
    minScale: 1.0,
    maxScale: 6.0,
  };
}

export function mapScreenToCanonical(
  point: ScreenPoint,
  transform: ViewportTransform,
): StrokePoint {
  const safeScale = transform.scale > 0 ? transform.scale : 1.0;
  return {
    x: (point.x - transform.offsetX) / safeScale,
    y: (point.y - transform.offsetY) / safeScale,
  };
}

export function mapCanonicalToScreen(
  point: StrokePoint,
  transform: ViewportTransform,
): ScreenPoint {
  return {
    x: point.x * transform.scale + transform.offsetX,
    y: point.y * transform.scale + transform.offsetY,
  };
}

/**
 * Phase 1 architecture skeleton stub for the platform-agnostic brush controller.
 */
export class CanvasBrushEngineStub implements BrushEngineController {
  private activeConfig: BrushConfig = DEFAULT_BRUSH_CONFIG;
  private viewport: ViewportTransform = createInitialViewportTransform();
  private gestureMode: GestureArbitrationMode = 'idle';

  public getBrushConfig(): BrushConfig {
    return this.activeConfig;
  }

  public getViewportTransform(): ViewportTransform {
    return this.viewport;
  }

  public setViewportTransform(transform: ViewportTransform): void {
    this.viewport = transform;
  }

  public getGestureMode(): GestureArbitrationMode {
    return this.gestureMode;
  }

  public setGestureMode(mode: GestureArbitrationMode): void {
    this.gestureMode = mode;
  }

  public screenToCanonical(
    point: ScreenPoint,
    transform: ViewportTransform = this.viewport,
  ): StrokePoint {
    return mapScreenToCanonical(point, transform);
  }

  public canonicalToScreen(
    point: StrokePoint,
    transform: ViewportTransform = this.viewport,
  ): ScreenPoint {
    return mapCanonicalToScreen(point, transform);
  }

  public loadDocument(_doc: FallbackCanvasDocument): void {
    // TODO(phase1-impl): Bind document, fit viewport to portrait bounds & reset history.
    throw new Error('CanvasBrushEngineStub.loadDocument is not implemented in Phase 1 skeleton.');
  }

  public setActiveTool(tool: BrushToolKind): void {
    this.activeConfig = { ...this.activeConfig, tool };
  }

  public updateBrushConfig(patch: Partial<BrushConfig>): void {
    this.activeConfig = { ...this.activeConfig, ...patch };
  }

  public beginStroke(_point: StrokePoint): BrushStroke {
    // TODO(phase1-impl): Guard against active two_finger_pan_zoom and start stroke.
    throw new Error('CanvasBrushEngineStub.beginStroke is not implemented in Phase 1 skeleton.');
  }

  public appendStrokePoint(_point: StrokePoint): void {
    // TODO(phase1-impl): Interpolate stroke points in canonical coordinates.
    throw new Error(
      'CanvasBrushEngineStub.appendStrokePoint is not implemented in Phase 1 skeleton.',
    );
  }

  public endStroke(): BrushStroke | null {
    // TODO(phase1-impl): Commit stroke into undo history and clear redo stack.
    throw new Error('CanvasBrushEngineStub.endStroke is not implemented in Phase 1 skeleton.');
  }

  public undo(): StrokeHistoryState {
    // TODO(phase1-impl): Pop last applied stroke and trigger LayerComposer re-render.
    throw new Error('CanvasBrushEngineStub.undo is not implemented in Phase 1 skeleton.');
  }

  public redo(): StrokeHistoryState {
    // TODO(phase1-impl): Re-apply last undone stroke and trigger LayerComposer re-render.
    throw new Error('CanvasBrushEngineStub.redo is not implemented in Phase 1 skeleton.');
  }

  public resetAllStrokes(): StrokeHistoryState {
    // TODO(phase1-impl): Clear all manual patches and restore raw TextIn erased output.
    throw new Error(
      'CanvasBrushEngineStub.resetAllStrokes is not implemented in Phase 1 skeleton.',
    );
  }

  public getHistoryState(): StrokeHistoryState {
    return {
      appliedStrokes: [],
      undoneStrokes: [],
      canUndo: false,
      canRedo: false,
    };
  }
}
