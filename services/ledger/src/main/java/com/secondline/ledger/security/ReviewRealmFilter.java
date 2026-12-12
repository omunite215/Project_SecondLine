package com.secondline.ledger.security;

import com.secondline.ledger.review.ReviewTokens;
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
 * OM-20 / ADR-022: authenticates a reviewer from the single Bearer credential (a review token only; run, service and
 * operator credentials are never accepted here). Authorities: ROLE_REVIEWER + ROLE_REVIEW_&lt;role&gt;; the role comes
 * from the user list at verification time. Anything else leaves the request anonymous and the chain denies it.
 */
final class ReviewRealmFilter extends OncePerRequestFilter {
    static final String ROLE_REVIEWER = "REVIEWER";
    static final String ROLE_CHECKER = "REVIEW_CHECKER";

    private final ReviewTokens tokens;

    ReviewRealmFilter(ReviewTokens tokens) {
        this.tokens = tokens;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        String bearer = RealmFilter.bearer(req);
        if (bearer != null) {
            tokens.verifyExpiring(bearer).ifPresent(v -> {
                var u = v.user();
                var auth = UsernamePasswordAuthenticationToken.authenticated(u.userId(), null, List.of(
                        new SimpleGrantedAuthority("ROLE_" + ROLE_REVIEWER),
                        new SimpleGrantedAuthority("ROLE_REVIEW_" + u.role().name().toUpperCase(java.util.Locale.ROOT))));
                auth.setDetails(v.expiresAt()); // ReviewEvents ends a stream at the token's expiry
                SecurityContext ctx = SecurityContextHolder.createEmptyContext();
                ctx.setAuthentication(auth);
                SecurityContextHolder.setContext(ctx);
            });
        }
        chain.doFilter(req, res);
    }
}
