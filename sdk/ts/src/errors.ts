/** Structured error hierarchy for the Virtual GPU Studio TypeScript SDK. */

export interface GpuStudioErrorOptions {
  code?: string;
  statusCode?: number;
  detail?: string;
  payload?: Record<string, unknown>;
}

export class GpuStudioError extends Error {
  readonly code: string;
  readonly statusCode: number | undefined;
  readonly detail: string;
  readonly payload: Record<string, unknown> | undefined;

  constructor(message: string, options: GpuStudioErrorOptions = {}) {
    super(message);
    this.name = new.target.name;
    this.code = options.code ?? "GPU_STUDIO_ERROR";
    this.statusCode = options.statusCode;
    this.detail = options.detail ?? message;
    this.payload = options.payload;
    Object.setPrototypeOf(this, new.target.prototype);
  }
}

export class AuthenticationError extends GpuStudioError {
  constructor(
    message = "Authentication failed against Virtual GPU Studio gateway.",
    options: GpuStudioErrorOptions = {},
  ) {
    super(message, {
      code: options.code ?? "AUTHENTICATION_ERROR",
      statusCode: options.statusCode ?? 401,
      detail: options.detail ?? message,
      payload: options.payload,
    });
  }
}

export class PolicyRejectedError extends GpuStudioError {
  constructor(
    message = "Request rejected by Virtual GPU Studio policy engine.",
    options: GpuStudioErrorOptions = {},
  ) {
    super(message, {
      code: options.code ?? "POLICY_REJECTED",
      statusCode: options.statusCode,
      detail: options.detail ?? message,
      payload: options.payload,
    });
  }
}

export class KillSwitchActiveError extends GpuStudioError {
  constructor(
    message = "Global kill switch is engaged; execution blocked.",
    options: GpuStudioErrorOptions = {},
  ) {
    super(message, {
      code: options.code ?? "KILL_SWITCH_ACTIVE",
      statusCode: options.statusCode,
      detail: options.detail ?? message,
      payload: options.payload,
    });
  }
}

export class QuotaExhaustedError extends GpuStudioError {
  constructor(
    message = "Provider quota exhausted or soft-cap locked.",
    options: GpuStudioErrorOptions = {},
  ) {
    super(message, {
      code: options.code ?? "QUOTA_EXHAUSTED",
      statusCode: options.statusCode,
      detail: options.detail ?? message,
      payload: options.payload,
    });
  }
}

export class ConfirmationRequiredError extends GpuStudioError {
  constructor(
    message = "Fan-out batch requires explicit confirmation before execution.",
    options: GpuStudioErrorOptions = {},
  ) {
    super(message, {
      code: options.code ?? "PREVIEW_REQUIRED",
      statusCode: options.statusCode,
      detail: options.detail ?? message,
      payload: options.payload,
    });
  }
}
