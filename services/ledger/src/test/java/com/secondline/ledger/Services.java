package com.secondline.ledger;

import com.secondline.ledger.journal.CashPostingService;
import com.secondline.ledger.admin.AdminController;
import com.secondline.ledger.export.NamespaceExporter;
import com.secondline.ledger.load.BundleGuard;
import com.secondline.ledger.read.ReadController;
import com.secondline.ledger.read.ReadService;
import com.secondline.ledger.web.ErrorAdvice;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import com.secondline.ledger.load.WorldBundleLoader;
import com.secondline.ledger.ns.NamespaceRepository;
import com.secondline.ledger.journal.JournalRepository;
import com.secondline.ledger.journal.ReversalService;
import com.secondline.ledger.journal.SecuritiesPostingService;
import com.secondline.ledger.positions.PositionProjection;
import javax.sql.DataSource;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.jdbc.support.JdbcTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/** Real services wired to the app role (ledger_svc), the way Spring wires them, without booting a context. */
public final class Services {
    public static final DataSource DS = LedgerDb.app();
    public static final JournalRepository REPO = new JournalRepository(JdbcClient.create(DS));
    // JdbcTransactionManager is what Spring Boot auto-configures.
    public static final TransactionTemplate TX = new TransactionTemplate(new JdbcTransactionManager(DS));

    private Services() {}

    public static CashPostingService cash() {
        return new CashPostingService(REPO, TX);
    }

    public static PositionProjection positions() {
        return new PositionProjection(JdbcClient.create(DS));
    }

    public static SecuritiesPostingService securities() {
        return new SecuritiesPostingService(REPO, positions(), TX);
    }

    public static ReversalService reversals() {
        return new ReversalService(REPO, positions(), TX);
    }

    public static NamespaceRepository namespaces() {
        return new NamespaceRepository(JdbcClient.create(DS));
    }

    private static final BundleGuard GUARD = new BundleGuard();  // loads the schemas once per JVM

    public static WorldBundleLoader loader() {
        return new WorldBundleLoader(JdbcClient.create(DS), GUARD, namespaces(), cash(), securities(), TX);
    }

    public static NamespaceExporter exporter() {
        return new NamespaceExporter(JdbcClient.create(DS), namespaces(), TX);
    }

    public static ReadService reads() {
        return new ReadService(JdbcClient.create(DS), namespaces(), TX);
    }

    /** The read routes with the real ErrorAdvice, without booting a context. */
    public static MockMvc readMvc() {
        return MockMvcBuilders.standaloneSetup(new ReadController(reads())).setControllerAdvice(new ErrorAdvice()).build();
    }

    /** The admin routes with the real ErrorAdvice, without booting a context. */
    public static MockMvc decisionsMvc() {
        return MockMvcBuilders.standaloneSetup(new com.secondline.ledger.decisions.DecisionController(namespaces(), JdbcClient.create(DS), TX,
                new com.secondline.ledger.actions.ReceiptWriter(JdbcClient.create(DS))))
                .setControllerAdvice(new ErrorAdvice()).build();
    }

    /** OM-17 SH-06: the on-path sample routes (internal append + admin read). */
    public static MockMvc onPathMvc() {
        return MockMvcBuilders.standaloneSetup(new com.secondline.ledger.onpath.OnPathSampleController(namespaces(), JdbcClient.create(DS)))
                .setControllerAdvice(new ErrorAdvice()).build();
    }

    public static MockMvc adminMvc() {
        return MockMvcBuilders.standaloneSetup(new AdminController(namespaces(), loader(), exporter(), JdbcClient.create(DS)))
                .setControllerAdvice(new ErrorAdvice()).build();
    }

    public static com.secondline.ledger.runs.RunState runState() {
        return new com.secondline.ledger.runs.RunState(JdbcClient.create(DS), namespaces());
    }

    /** OM-12: the durable run-state routes with the real ErrorAdvice. */
    public static MockMvc runsMvc() {
        return MockMvcBuilders.standaloneSetup(new com.secondline.ledger.runs.RunController(runState()))
                .setControllerAdvice(new ErrorAdvice()).build();
    }

    /** OM-30 review #126: the end-of-run drain-check route with the real ErrorAdvice. */
    public static MockMvc runEndMvc(com.secondline.ledger.runs.RunEndCheck check) {
        return MockMvcBuilders.standaloneSetup(new com.secondline.ledger.runs.RunEndController(check))
                .setControllerAdvice(new ErrorAdvice()).build();
    }

    public static com.secondline.ledger.actions.EvidenceValidator evidenceValidator() {
        return new com.secondline.ledger.actions.EvidenceValidator(JdbcClient.create(DS));
    }

    public static com.secondline.ledger.actions.Breaks breaks() {
        return new com.secondline.ledger.actions.Breaks(JdbcClient.create(DS));
    }

    public static com.secondline.ledger.actions.AdjustmentValidator adjustmentValidator() {
        return new com.secondline.ledger.actions.AdjustmentValidator(JdbcClient.create(DS));
    }

    public static com.secondline.ledger.actions.ClassifyValidator classifyValidator() {
        return new com.secondline.ledger.actions.ClassifyValidator(JdbcClient.create(DS));
    }

    public static com.secondline.ledger.actions.BookingCorrectionValidator correctionValidator() {
        return new com.secondline.ledger.actions.BookingCorrectionValidator(JdbcClient.create(DS));
    }

    public static com.secondline.ledger.actions.CorporateActionValidator caValidator() {
        return new com.secondline.ledger.actions.CorporateActionValidator(JdbcClient.create(DS));
    }

    /** Pre-OM-30 tests: a watched supervisor (HEALTHY), so their runs keep supervisor_gap = false. */
    public static com.secondline.ledger.actions.ActionExecutor executor(com.secondline.ledger.actions.OutboxWriter outbox) {
        return executor(outbox, com.secondline.ledger.supervisor.SupervisorHealth.Reading::healthy);
    }

    /** OM-30: the executor with a given supervisor-health reading (and a live I9 reading, so pre-OM-35 runs stay unflagged). */
    public static com.secondline.ledger.actions.ActionExecutor executor(com.secondline.ledger.actions.OutboxWriter outbox,
                                                                        com.secondline.ledger.supervisor.SupervisorHealth health) {
        return executor(outbox, health, () -> true);
    }

    /** OM-35: the executor with given supervisor-health and I9 readings. */
    public static com.secondline.ledger.actions.ActionExecutor executor(com.secondline.ledger.actions.OutboxWriter outbox,
                                                                        com.secondline.ledger.supervisor.SupervisorHealth health,
                                                                        com.secondline.ledger.supervisor.SupervisorI9 i9) {
        JdbcClient jdbc = JdbcClient.create(DS);
        return new com.secondline.ledger.actions.ActionExecutor(jdbc, TX, namespaces(), runState(), breaks(), evidenceValidator(),
                classifyValidator(), adjustmentValidator(), correctionValidator(), caValidator(),
                new com.secondline.ledger.actions.JdbcIdempotencyGuard(jdbc), approvals(),
                new com.secondline.ledger.actions.ReceiptWriter(jdbc), outbox,
                new com.secondline.ledger.actions.AdjustmentHandler(cash(), namespaces()),
                new com.secondline.ledger.actions.BookingCorrectionHandler(jdbc, cash(), securities(), reversals()),
                new com.secondline.ledger.actions.CorporateActionHandler(jdbc, securities(), reversals(), namespaces()), health, i9);
    }

    /** OM-11: the approvals clock tests move forward to expire approvals (shared; reset by tests that move it). */
    public static final MutableClock CLOCK = new MutableClock();

    public static com.secondline.ledger.approvals.JdbcApprovals approvals() {
        return new com.secondline.ledger.approvals.JdbcApprovals(JdbcClient.create(DS), TX,
                new com.secondline.ledger.actions.ReceiptWriter(JdbcClient.create(DS)), CLOCK);
    }

    /** OM-11: the approval status read + the checker decision, with the real ErrorAdvice. */
    public static MockMvc approvalsMvc() {
        return approvalsMvc(true); // the tests drive the SCRIPTED reviewer route (ADR-014 Addendum C)
    }

    public static MockMvc approvalsMvc(boolean scriptedCheckerEnabled) {
        return MockMvcBuilders.standaloneSetup(new com.secondline.ledger.approvals.ApprovalController(approvals(), namespaces(), scriptedCheckerEnabled))
                .setControllerAdvice(new ErrorAdvice()).build();
    }

    /** OM-14 review #100: the receipt-chain and checkpoint export routes, with the real ErrorAdvice. */
    /** OM-32: the operator decision export (keyset by seq). */
    public static MockMvc decisionExportMvc() {
        return MockMvcBuilders.standaloneSetup(new com.secondline.ledger.decisions.DecisionExportController(namespaces(), JdbcClient.create(DS)))
                .setControllerAdvice(new ErrorAdvice()).build();
    }

    public static MockMvc receiptsMvc() {
        return MockMvcBuilders.standaloneSetup(new com.secondline.ledger.receipts.ReceiptExportController(namespaces(), JdbcClient.create(DS)))
                .setControllerAdvice(new ErrorAdvice()).build();
    }

    /** OM-34 (ADR-024): the supervisor's transaction-lines route, with the real ErrorAdvice. */
    public static MockMvc supervisorMvc() {
        return MockMvcBuilders.standaloneSetup(new com.secondline.ledger.supervisor.TransactionLinesController(namespaces(), JdbcClient.create(DS)))
                .setControllerAdvice(new ErrorAdvice()).build();
    }

    /** A clock tests can move; starts at the system time. */
    public static final class MutableClock extends java.time.Clock {
        private volatile java.time.Duration offset = java.time.Duration.ZERO;

        public void advance(java.time.Duration d) {
            offset = offset.plus(d);
        }

        public void reset() {
            offset = java.time.Duration.ZERO;
        }

        @Override
        public java.time.ZoneId getZone() {
            return java.time.ZoneOffset.UTC;
        }

        @Override
        public java.time.Clock withZone(java.time.ZoneId zone) {
            return this;
        }

        @Override
        public java.time.Instant instant() {
            return java.time.Instant.now().plus(offset);
        }
    }

    /** OM-08: POST …/actions with the real ErrorAdvice and the real outbox. */
    public static MockMvc actionsMvc() {
        return actionsMvc(new com.secondline.ledger.actions.JdbcOutboxWriter(JdbcClient.create(DS)));
    }

    /** OM-08: the same route with a given outbox writer (a failing one proves the rollback). */
    public static MockMvc actionsMvc(com.secondline.ledger.actions.OutboxWriter outbox) {
        return MockMvcBuilders.standaloneSetup(new com.secondline.ledger.actions.ActionController(executor(outbox)))
                .setControllerAdvice(new ErrorAdvice()).build();
    }

    /** OM-30: the actions route with the real outbox and a given supervisor-health reading. */
    public static MockMvc actionsMvc(com.secondline.ledger.supervisor.SupervisorHealth health) {
        com.secondline.ledger.actions.OutboxWriter outbox = new com.secondline.ledger.actions.JdbcOutboxWriter(JdbcClient.create(DS));
        return MockMvcBuilders.standaloneSetup(new com.secondline.ledger.actions.ActionController(executor(outbox, health)))
                .setControllerAdvice(new ErrorAdvice()).build();
    }

    /** OM-35: the actions route with the real outbox and given supervisor-health and I9 readings. */
    public static MockMvc actionsMvc(com.secondline.ledger.supervisor.SupervisorHealth health, com.secondline.ledger.supervisor.SupervisorI9 i9) {
        com.secondline.ledger.actions.OutboxWriter outbox = new com.secondline.ledger.actions.JdbcOutboxWriter(JdbcClient.create(DS));
        return MockMvcBuilders.standaloneSetup(new com.secondline.ledger.actions.ActionController(executor(outbox, health, i9)))
                .setControllerAdvice(new ErrorAdvice()).build();
    }
}
