package com.secondline.ledger.security;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.List;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContext;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * OM-34 (ADR-024): authenticates the supervisor from the single Bearer credential (a supervisor service token for
 * aud ledger-supervisor only; gateway, operator, run and review credentials are never accepted). The token carries
 * no ns: the supervisor watches every run, and the route still scopes each read to one ns and run. Anything else
 * leaves the request anonymous and the chain denies it.
 */
final class SupervisorRealmFilter extends OncePerRequestFilter {
    static final String ROLE_SUPERVISOR = "SUPERVISOR";

    private final SupervisorTokenVerifier verifier;

    SupervisorRealmFilter(SupervisorTokenVerifier verifier) {
        this.verifier = verifier;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        String bearer = RealmFilter.bearer(req);
        if (bearer != null && verifier.verify(bearer)) {
            var auth = UsernamePasswordAuthenticationToken.authenticated("supervisor", null,
                    List.of(new SimpleGrantedAuthority("ROLE_" + ROLE_SUPERVISOR)));
            SecurityContext ctx = SecurityContextHolder.createEmptyContext();
            ctx.setAuthentication(auth);
            SecurityContextHolder.setContext(ctx);
        }
        chain.doFilter(req, res);
    }
}
