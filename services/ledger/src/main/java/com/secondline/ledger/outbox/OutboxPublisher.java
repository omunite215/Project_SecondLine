package com.secondline.ledger.outbox;

/**
 * Sends one event and returns only after the broker acknowledged it (OM-13). A {@link PublishFailed} is an ordinary
 * broker failure: the relay stops the batch and retries later. Anything else escapes the relay's transaction, which
 * rolls back every mark of the batch, the same as a crash between publish and mark (T-SWE-03).
 */
public interface OutboxPublisher {
    void publish(OutboxRecord event) throws PublishFailed;

    final class PublishFailed extends Exception {
        public PublishFailed(String message, Throwable cause) {
            super(message, cause);
        }
    }
}
