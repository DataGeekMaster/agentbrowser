/**
 * Exceptions raised by the internal browser profile sampler.
 */

export class SamplerError extends Error {
	constructor(message: string) {
		super(message);
		this.name = "SamplerError";
	}
}

export class InvalidConstraints extends SamplerError {
	constructor(message: string) {
		super(message);
		this.name = "InvalidConstraints";
	}
}

export class RestrictiveConstraints extends InvalidConstraints {
	constructor(message: string) {
		super(message);
		this.name = "RestrictiveConstraints";
	}
}

export class InvalidNode extends SamplerError {
	constructor(message: string) {
		super(message);
		this.name = "InvalidNode";
	}
}

export class NodePathError extends InvalidNode {
	constructor(message: string) {
		super(message);
		this.name = "NodePathError";
	}
}

export class CannotTraceLargeConfigSpace extends Error {
	constructor(message: string) {
		super(message);
		this.name = "CannotTraceLargeConfigSpace";
	}
}
