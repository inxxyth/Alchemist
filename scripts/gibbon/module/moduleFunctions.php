<?php
/*
MSOE Dashboard — Gibbon v31 Custom Module Helper Functions (G3 SSO)
*/

if (!function_exists('msoeGetApiBaseUrl')) {
    function msoeGetApiBaseUrl(): string
    {
        $url = getenv('MSOE_API_URL');
        if ($url === false || trim($url) === '') {
            $url = 'http://127.0.0.1:8000';
        }
        return rtrim(trim($url), '/');
    }
}

if (!function_exists('msoeGetWebUrl')) {
    /** SPA URL as seen by the browser: same-origin proxy by default. */
    function msoeGetWebUrl(): string
    {
        $url = getenv('MSOE_WEB_URL');
        if ($url === false || trim($url) === '') {
            $url = '/alchemist/app/';
        }
        $url = trim($url);
        if (substr($url, -1) !== '/') {
            $url .= '/';
        }
        return $url;
    }
}

if (!function_exists('msoeGetSchoolId')) {
    function msoeGetSchoolId(): string
    {
        $school = getenv('MSOE_SCHOOL_ID');
        if ($school === false || trim($school) === '') {
            return 'default';
        }
        return trim($school);
    }
}

if (!function_exists('msoeGetSharedSecret')) {
    /** Never rendered: the secret only signs the assertion server-side. */
    function msoeGetSharedSecret(): string
    {
        $secret = getenv('MSOE_GIBBON_SHARED_SECRET');
        return $secret === false ? '' : trim($secret);
    }
}

if (!function_exists('msoeB64Url')) {
    function msoeB64Url(string $raw): string
    {
        return rtrim(strtr(base64_encode($raw), '+/', '-_'), '=');
    }
}

if (!function_exists('msoeMapRole')) {
    /** Map a Gibbon role onto the four Alchemist roles. */
    function msoeMapRole($connection2, string $gibbonRoleID): string
    {
        $name = '';
        $category = '';
        try {
            $statement = $connection2->prepare(
                'SELECT name, category FROM gibbonRole WHERE gibbonRoleID=:gibbonRoleID'
            );
            $statement->execute(['gibbonRoleID' => $gibbonRoleID]);
            $row = $statement->fetch();
            if ($row) {
                $name = strtolower(trim((string) $row['name']));
                $category = strtolower(trim((string) $row['category']));
            }
        } catch (Throwable $error) {
            // Fall through to the least-privileged role.
            $name = '';
            $category = '';
        }

        $haystack = $name . ' ' . $category;
        if (strpos($haystack, 'admin') !== false) {
            return 'admin';
        }
        if (strpos($haystack, 'principal') !== false || strpos($haystack, 'head teacher') !== false) {
            return 'principal';
        }
        if (strpos($haystack, 'compliance') !== false || strpos($haystack, 'safeguard') !== false) {
            return 'compliance';
        }
        return 'teacher';
    }
}

if (!function_exists('msoeGetPersonDetails')) {
    function msoeGetPersonDetails($connection2, string $gibbonPersonID): array
    {
        try {
            $statement = $connection2->prepare(
                'SELECT firstName, preferredName, surname, email FROM gibbonPerson '
                . 'WHERE gibbonPersonID=:gibbonPersonID'
            );
            $statement->execute(['gibbonPersonID' => $gibbonPersonID]);
            $row = $statement->fetch();
            if ($row) {
                $first = trim((string) ($row['preferredName'] ?: $row['firstName']));
                return [
                    'name' => trim($first . ' ' . (string) $row['surname']),
                    'email' => (string) $row['email'],
                ];
            }
        } catch (Throwable $error) {
            // Name/email are display-only; the person id remains authoritative.
        }
        return ['name' => '', 'email' => ''];
    }
}

if (!function_exists('msoeSignAssertion')) {
    /**
     * Sign the single-use Gibbon assertion understood by auth_gibbon.py:
     * base64url(json) . base64url(HMAC-SHA256(base64url(json))).
     */
    function msoeSignAssertion(string $personID, string $role, string $schoolID, array $person = []): string
    {
        $secret = msoeGetSharedSecret();
        if ($secret === '') {
            return '';
        }
        $payload = [
            'person_id' => $personID,
            'role' => $role,
            'school_id' => $schoolID,
            'ts' => time(),
            'nonce' => bin2hex(random_bytes(16)),
        ];
        if (!empty($person['name'])) {
            $payload['name'] = $person['name'];
        }
        if (!empty($person['email'])) {
            $payload['email'] = $person['email'];
        }
        $encoded = msoeB64Url(json_encode($payload, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE));
        $signature = hash_hmac('sha256', $encoded, $secret, true);
        return $encoded . '.' . msoeB64Url($signature);
    }
}

if (!function_exists('msoeDashboardUrl')) {
    function msoeDashboardUrl(string $assertion): string
    {
        $url = msoeGetWebUrl();
        if ($assertion !== '') {
            $url .= '#gibbon=' . rawurlencode($assertion);
        }
        return $url;
    }
}

if (!function_exists('msoeGetEndpoints')) {
    function msoeGetEndpoints(): array
    {
        $base = msoeGetApiBaseUrl();
        return [
            'base'      => $base,
            'web'       => msoeGetWebUrl(),
            'docs'      => $base . '/docs',
            'health'    => $base . '/health',
            'sisStatus' => $base . '/api/v1/sis/status',
            'approvals' => $base . '/api/v1/approvals/pending',
        ];
    }
}
