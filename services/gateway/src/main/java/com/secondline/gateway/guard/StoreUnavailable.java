package com.secondline.gateway.guard;

/** The run store (Redis) could not answer; the guard falls back to the ledger or fails closed. */
public class StoreUnavailable extends RuntimeException {
    public StoreUnavailable(String message) {
        super(message);
    }

    public StoreUnavailable(String message, Throwable cause) {
        super(message, cause);
    }
}
