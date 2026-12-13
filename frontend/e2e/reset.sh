pkill -f run_api.py; sleep 1; rm -f /var/tmp/p2e2e.db /var/tmp/p2codes.jsonl
(nohup python3 run_api.py > api.log 2>&1 &); sleep 4
K='-H x-internal-key:e2e-key -H content-type:application/json'; A=localhost:8771
curl -s -o /dev/null $K -d '{"loan_number":"R000801","borrower_name":"Dana Test","borrower_email":"dana@example.org","stage":"Conditions","property_address":"12 Harbor View, Irvine CA","loan_type":"DSCR 30yr","loan_amount":640000,"rate":6.875,"est_closing_date":"Jan 9"}' $A/internal/loans/upsert
curl -s -o /dev/null $K -d '{"loan_number":"R000802","borrower_name":"Dana Test","borrower_email":"dana@example.org","stage":"Funded","property_address":"88 Old Oak Ln, Tustin CA","loan_type":"Conv 30yr","loan_amount":410000}' $A/internal/loans/upsert
curl -s -o /dev/null $K -d '{"loan_number":"R000803","borrower_name":"Other Person","borrower_email":"other@example.org","stage":"Processing","property_address":"1 Elsewhere"}' $A/internal/loans/upsert
curl -s -o /dev/null $K -d '[{"title":"Mortgage statement","detail":"Most recent statement for 88 Old Oak","done":false},{"title":"Homeowners insurance declarations","done":false},{"title":"2 months bank statements","done":false},{"title":"Pay stubs (30 days)","done":true},{"title":"Photo ID","done":true}]' $A/internal/loans/R000801/conditions
curl -s -o /dev/null $K -d '[{"title":"Refi check-up","body":"Rates moved. See if a refinance could lower your payment on a past loan.","cta_label":"Call Jay","cta_url":"tel:9497350829","audience":"funded"}]' $A/internal/promotions
echo seeded
