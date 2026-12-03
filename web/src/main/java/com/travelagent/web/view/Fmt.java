package com.travelagent.web.view;

import com.travelagent.web.contract.Money;
import com.travelagent.web.contract.PlanResult;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.text.NumberFormat;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.stream.Collectors;
import org.springframework.stereotype.Component;

/**
 * Presentation helpers exposed to templates as {@code fmt}. All methods are null-safe and never throw:
 * model-generated values that cannot be parsed are shown as plain text.
 */
@Component
public class Fmt {

    private static final DateTimeFormatter DATE = DateTimeFormatter.ofPattern("d MMM yyyy", Locale.ENGLISH);
    private static final DateTimeFormatter DATE_TIME = DateTimeFormatter.ofPattern("d MMM, HH:mm", Locale.ENGLISH);

    /** "VISA_REQUIRED" becomes "Visa required". */
    public static String humanize(String enumValue) {
        if (enumValue == null || enumValue.isBlank()) {
            return "";
        }
        String s = enumValue.trim().replace('_', ' ').toLowerCase(Locale.ENGLISH);
        return Character.toUpperCase(s.charAt(0)) + s.substring(1);
    }

    public String label(String enumValue) {
        return humanize(enumValue);
    }

    /**
     * The one muted "Automatic check" line of the visa tab (A10 J2): why the automatic entry-rule check ended as it did,
     * in words. Null when no row carries a reason. The reason is an enum from the agent; anything else is ignored.
     */
    public String researchReasonLine(java.util.List<com.travelagent.web.contract.PlanResult.EntryResearchInfo> rows) {
        if (rows == null) {
            return null;
        }
        for (var row : rows) {
            if (row == null || row.reason() == null) {
                continue;
            }
            String words = switch (row.reason()) {
                case "NO_RESULTS" -> "no official page found";
                case "FETCH_FAILED" -> "official page could not be read";
                case "NO_MATCH" -> "page did not state the rule";
                case "LLM_FAILED" -> "page could not be interpreted";
                case "CACHED" -> "from a recent check";
                default -> null;
            };
            if (words != null) {
                return "Automatic check: " + words;
            }
        }
        return null;
    }

    /** Restaurant price level; UNKNOWN is never shown as "Unknown". */
    public String priceLevel(String level) {
        if (level == null || level.isBlank()) {
            return "";
        }
        return "UNKNOWN".equals(level) ? PRICE_NOT_LISTED : humanize(level);
    }

    /** Entry requirement in the traveler table: an unconfirmed rule never reads "Unknown". */
    public String requirementLabel(String requirement) {
        return requirement == null || requirement.isBlank() || "UNKNOWN".equals(requirement)
                ? "Not confirmed" : humanize(requirement);
    }

    public static final String PRICE_NOT_LISTED = "Price not listed";

    /** 435 becomes "7h 15m". */
    public String duration(Integer minutes) {
        if (minutes == null || minutes < 0) {
            return "";
        }
        int h = minutes / 60;
        int m = minutes % 60;
        if (h == 0) {
            return m + "m";
        }
        return m == 0 ? h + "h" : h + "h " + m + "m";
    }

    public String money(Money m) {
        if (m == null || m.amount() == null) {
            return "—";
        }
        NumberFormat nf = NumberFormat.getNumberInstance(Locale.ENGLISH);
        boolean whole = m.amount().stripTrailingZeros().scale() <= 0;
        nf.setMinimumFractionDigits(whole ? 0 : 2);
        nf.setMaximumFractionDigits(2);
        String cur = m.currency() == null ? "" : m.currency() + " ";
        return cur + nf.format(m.amount());
    }

    /** Absolute amount: "Over budget by" never shows a minus sign (the contract keeps the signed difference). */
    public String moneyAbs(Money m) {
        if (m == null || m.amount() == null) {
            return "—";
        }
        return money(new Money(m.amount().abs(), m.currency()));
    }

    public String number(BigDecimal n) {
        if (n == null) {
            return "";
        }
        return n.stripTrailingZeros().toPlainString();
    }

    public String date(String iso) {
        if (iso == null || iso.isBlank()) {
            return "";
        }
        try {
            return DATE.format(LocalDate.parse(iso.length() > 10 ? iso.substring(0, 10) : iso));
        } catch (DateTimeParseException e) {
            return iso;
        }
    }

    /** "2027-05-12T08:35" becomes "12 May, 08:35". */
    public String dateTime(String iso) {
        if (iso == null || iso.isBlank()) {
            return "";
        }
        try {
            return DATE_TIME.format(LocalDateTime.parse(iso.length() > 19 ? iso.substring(0, 19) : iso));
        } catch (DateTimeParseException e) {
            return iso;
        }
    }

    public boolean isOverdue(String isoDate) {
        try {
            return isoDate != null && LocalDate.parse(isoDate).isBefore(LocalDate.now(ZoneOffset.UTC));
        } catch (DateTimeParseException e) {
            return false;
        }
    }

    /** Bootstrap badge colour for status-like enum values. */
    public String badge(String value) {
        if (value == null) {
            return "text-bg-secondary";
        }
        return switch (value) {
            case "VISA_FREE", "NOT_REQUIRED_RESIDENT", "OK", "HIGH", "UNDER", "SUCCEEDED", "GOVERNMENT",
                 "AUTHORIZED_PROVIDER", "QUOTED" -> "text-bg-success";
            case "EVISA", "ETA_REQUIRED", "VISA_ON_ARRIVAL", "MEDIUM", "WITHIN", "PARTIAL", "RUNNING",
                 "MIXED" -> "text-bg-info";
            case "VISA_REQUIRED", "NO_ADMISSION", "OVER", "FAILED" -> "text-bg-danger";
            case "FALLBACK", "LOW", "ESTIMATED", "COMMERCIAL", "INCOMPLETE" -> "text-bg-warning";
            default -> "text-bg-secondary";
        };
    }

    /** Alert colour class for warning severities. */
    public String severityClass(String severity) {
        if (severity == null) {
            return "alert-secondary";
        }
        return switch (severity) {
            case "HIGH" -> "alert-danger";
            case "MEDIUM" -> "alert-warning";
            case "LOW" -> "alert-info";
            default -> "alert-secondary";
        };
    }

    public String severityIcon(String severity) {
        if (severity == null) {
            return "bi-info-circle";
        }
        return switch (severity) {
            case "HIGH" -> "bi-exclamation-octagon";
            case "MEDIUM" -> "bi-exclamation-triangle";
            default -> "bi-info-circle";
        };
    }

    /** Percentage (0-100, capped) of part relative to whole. */
    public int percent(Money part, Money whole) {
        if (part == null || whole == null || part.amount() == null || whole.amount() == null
                || whole.amount().signum() <= 0) {
            return 0;
        }
        BigDecimal pct = part.amount().multiply(BigDecimal.valueOf(100))
                .divide(whole.amount(), 0, RoundingMode.HALF_UP);
        return Math.max(0, Math.min(100, pct.intValue()));
    }

    /** Whole percentage of part relative to whole, NOT capped (4.5 times the budget reads 451). The bar keeps {@link #percent}. */
    public int percentUncapped(Money part, Money whole) {
        if (part == null || whole == null || part.amount() == null || whole.amount() == null
                || whole.amount().signum() <= 0) {
            return 0;
        }
        return Math.max(0, part.amount().multiply(BigDecimal.valueOf(100))
                .divide(whole.amount(), 0, RoundingMode.HALF_UP).intValue());
    }

    public String who(Map<String, String> names, String ref) {
        if (ref == null) {
            return "";
        }
        if ("ALL".equalsIgnoreCase(ref)) {
            return "All travelers";
        }
        String n = names == null ? null : names.get(ref);
        return n == null || n.isBlank() ? ref : n;
    }

    public String whoList(Map<String, String> names, List<String> refs) {
        if (refs == null || refs.isEmpty()) {
            return "";
        }
        return refs.stream().map(r -> who(names, r)).collect(Collectors.joining(", "));
    }

    public String join(List<String> values) {
        return values == null ? "" : values.stream().filter(v -> v != null && !v.isBlank())
                .collect(Collectors.joining(", "));
    }

    /** Array of 1..n for star rendering; empty for null/non-positive. */
    public int[] seq(Integer n) {
        int count = n == null ? 0 : Math.max(0, Math.min(n, 10));
        int[] out = new int[count];
        for (int i = 0; i < count; i++) {
            out[i] = i + 1;
        }
        return out;
    }

    public boolean notEmpty(List<?> list) {
        return list != null && !list.isEmpty();
    }

    /** Restaurants referenced by id (itinerary day assignments), in the order of the ids. */
    public List<PlanResult.Restaurant> restaurantsFor(PlanResult plan, List<String> ids) {
        if (plan == null || plan.dining() == null || plan.dining().restaurants() == null || ids == null) {
            return List.of();
        }
        return ids.stream()
                .map(id -> plan.dining().restaurants().stream()
                        .filter(r -> id != null && id.equals(r.id())).findFirst().orElse(null))
                .filter(java.util.Objects::nonNull)
                .toList();
    }

    /** Distinct restaurant cities, for the Food tab filter. */
    public List<String> cities(List<PlanResult.Restaurant> restaurants) {
        if (restaurants == null) {
            return List.of();
        }
        return restaurants.stream().map(PlanResult.Restaurant::city)
                .filter(c -> c != null && !c.isBlank()).distinct().sorted().toList();
    }

    /** Timeline sorted by due date (ISO strings sort chronologically; undated items last). */
    public List<PlanResult.TimelineItem> sortedTimeline(List<PlanResult.TimelineItem> items) {
        if (items == null) {
            return List.of();
        }
        return items.stream()
                .sorted(java.util.Comparator.comparing(
                        (PlanResult.TimelineItem t) -> t.dueDate() == null ? "9999-99-99" : t.dueDate()))
                .toList();
    }

    /** CSS-safe slug for filter data attributes. */
    public String slug(String s) {
        return s == null ? "" : s.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]+", "-");
    }
}
