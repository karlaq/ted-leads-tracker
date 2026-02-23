#!/usr/bin/env python3
"""
TED to Google Sheets Integration - Cloud Edition
Runs entirely on GitHub Actions - no local setup needed
Automatically updates your Leads Tracker with new EU tender opportunities
"""

import requests
import json
import os
import sys
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any
import gspread
from oauth2client.service_account import ServiceAccountCredentials


class TEDtoSheetsIntegration:
    """Integrate TED API data with Google Sheets"""
    
    TED_API_URL = "https://ted.europa.eu/api/v3.0/notices/search"
    
    def __init__(self, google_sheet_id: str, credentials_json: str):
        """
        Initialize integration
        
        Args:
            google_sheet_id: Google Sheet ID (from URL)
            credentials_json: Google service account credentials as JSON string
        """
        self.sheet_id = google_sheet_id
        self.credentials_json = credentials_json
        self.sheet = None
        self.worksheet = None
        self.authenticate_google_sheets()
    
    def authenticate_google_sheets(self):
        """Authenticate with Google Sheets API"""
        try:
            # Parse credentials from JSON string
            creds_dict = json.loads(self.credentials_json)
            
            scope = [
                'https://spreadsheets.google.com/feeds',
                'https://www.googleapis.com/auth/drive'
            ]
            
            # Create credentials from dictionary
            creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
            
            client = gspread.authorize(creds)
            self.sheet = client.open_by_key(self.sheet_id)
            self.worksheet = self.sheet.sheet1  # First worksheet
            
            print("✓ Successfully authenticated with Google Sheets")
        except Exception as e:
            print(f"✗ Failed to authenticate: {e}")
            sys.exit(1)
    
    def get_last_publication_date(self) -> Optional[str]:
        """
        Get the last publication date from the spreadsheet
        
        Returns:
            Last date as YYYY-MM-DD string, or None if sheet is empty
        """
        try:
            # Get all values from the sheet
            all_values = self.worksheet.get_all_values()
            
            if len(all_values) <= 1:
                print("Sheet is empty or has only headers")
                return None
            
            # Get the last row
            last_row = all_values[-1]
            
            if not last_row or not last_row[0]:
                print("No date found in last row")
                return None
            
            last_date_str = last_row[0].strip()
            
            # Validate date format
            try:
                datetime.strptime(last_date_str, "%Y-%m-%d")
                print(f"Last recorded date: {last_date_str}")
                return last_date_str
            except ValueError:
                print(f"Invalid date format in sheet: {last_date_str}")
                return None
        
        except Exception as e:
            print(f"Could not read last date: {e}")
            return None
    
    def query_ted_api(self, start_date: str, end_date: str) -> List[Dict[str, Any]]:
        """
        Query TED API for new opportunities
        
        Args:
            start_date: Start date (YYYY-MM-DD)
            end_date: End date (YYYY-MM-DD)
        
        Returns:
            List of tender notices
        """
        print(f"\n📋 Querying TED API for notices from {start_date} to {end_date}...")
        
        all_results = []
        next_token = None
        page_count = 0
        
        while True:
            payload = {
                "query": f"pub-date>={start_date} AND pub-date<={end_date}",
                "pageSize": 250,
                "fields": ["ND", "PD"]
            }
            
            if next_token:
                payload["iterationNextToken"] = next_token
            
            try:
                headers = {
                    "User-Agent": "TEDLeadsTracker/1.0 (GitHub Actions)",
                    "Content-Type": "application/json"
                }
                
                response = requests.post(
                    self.TED_API_URL,
                    json=payload,
                    headers=headers,
                    timeout=30
                )
                response.raise_for_status()
                data = response.json()
                
            except requests.exceptions.RequestException as e:
                print(f"✗ API request failed: {e}")
                break
            
            results = data.get('results', [])
            all_results.extend(results)
            page_count += 1
            
            print(f"  Page {page_count}: Retrieved {len(results)} notices")
            
            next_token = data.get('iterationNextToken')
            if not next_token:
                break
        
        print(f"✓ Total notices retrieved: {len(all_results)}")
        return all_results
    
    def extract_opportunity_info(self, notice: Dict) -> Optional[Dict[str, Any]]:
        """
        Extract relevant opportunity information from a TED notice
        
        Args:
            notice: Raw notice from TED API
        
        Returns:
            Dictionary with: publish_date, description, budget, fwc
        """
        try:
            nd = notice.get('ND', {})
            pd = notice.get('PD', {})
            
            # Extract publication date
            pub_date = pd.get('NOTICE_DATE', '')
            if not pub_date:
                return None
            
            # Extract description/title
            description = nd.get('NOTICE_TITLE', '')
            if not description:
                description = notice.get('docid', 'Unknown')
            
            # Extract budget (estimated value)
            budget = ''
            if 'ESTIMATED_VALUE' in nd:
                est_val = nd['ESTIMATED_VALUE']
                if isinstance(est_val, dict):
                    val = est_val.get('VALUE') or est_val.get('VALUE_RANGE_HIGH', '')
                    currency = est_val.get('CURRENCY', 'EUR')
                    if val:
                        budget = f"€{val}" if currency == 'EUR' else f"{val} {currency}"
                else:
                    budget = f"€{est_val}" if est_val else ""
            
            # Extract Framework Agreement info
            fwc = 'No'
            notice_type = nd.get('NOTICE_TYPE', '')
            if notice_type and 'framework' in str(notice_type).lower():
                fwc = 'Yes'
            
            return {
                'publish_date': pub_date,
                'description': description[:200],  # Limit to 200 chars
                'budget': budget,
                'fwc': fwc,
                'docid': notice.get('docid', '')
            }
        
        except Exception as e:
            print(f"Error extracting info: {e}")
            return None
    
    def get_existing_docids(self) -> set:
        """
        Get all existing document IDs to avoid duplicates
        
        Returns:
            Set of docids already in the sheet
        """
        try:
            all_values = self.worksheet.get_all_values()
            existing_ids = set()
            
            # Scan all rows for potential docids (stored in last column)
            for row in all_values[1:]:  # Skip header
                if len(row) > 0:
                    # Check first column (might have docid appended)
                    # This is a simple check - adjust if you store docid elsewhere
                    existing_ids.add(str(row[0]) if row else '')
            
            return existing_ids
        except Exception:
            return set()
    
    def add_new_opportunities(self, opportunities: List[Dict]) -> int:
        """
        Add new opportunities to the Google Sheet
        
        Args:
            opportunities: List of opportunity dictionaries
        
        Returns:
            Number of records added
        """
        if not opportunities:
            print("No new opportunities to add")
            return 0
        
        existing_ids = self.get_existing_docids()
        new_count = 0
        
        for opp in opportunities:
            if opp is None:
                continue
            
            # Skip if duplicate
            if opp['docid'] in existing_ids:
                print(f"  ⊘ Skipping duplicate: {opp['description'][:50]}...")
                continue
            
            try:
                # Prepare row data (columns: Publish Date, Description, Budget, FwC)
                row = [
                    opp['publish_date'],
                    opp['description'],
                    opp['budget'],
                    opp['fwc']
                ]
                
                # Append row to sheet
                self.worksheet.append_row(row)
                new_count += 1
                
                print(f"  ✓ Added: {opp['description'][:50]}...")
            
            except Exception as e:
                print(f"  ✗ Error adding opportunity: {e}")
        
        return new_count
    
    def run_update(self):
        """
        Run the full update: fetch new opportunities and add to sheet
        """
        print("\n" + "=" * 70)
        print("🚀 TED Leads Tracker - Update Starting")
        print(f"   Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}")
        print("=" * 70)
        
        # Determine date range
        start_date = self.get_last_publication_date()
        
        if not start_date:
            # Default to 7 days ago if no previous date found
            start_date = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
            print(f"No previous date found, defaulting to 7 days ago: {start_date}")
        
        end_date = datetime.now().strftime("%Y-%m-%d")
        
        # Query TED API
        raw_notices = self.query_ted_api(start_date, end_date)
        
        if not raw_notices:
            print("\n⚠ No opportunities found in date range")
            print("=" * 70)
            return 0
        
        # Extract opportunity info
        opportunities = []
        for notice in raw_notices:
            opp = self.extract_opportunity_info(notice)
            if opp:
                opportunities.append(opp)
        
        print(f"\nProcessing {len(opportunities)} opportunities...")
        
        # Add to sheet
        added_count = self.add_new_opportunities(opportunities)
        
        print("\n" + "=" * 70)
        print(f"✅ Update Complete: Added {added_count} new opportunities")
        print(f"   Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}")
        print("=" * 70 + "\n")
        
        return added_count


def main():
    """Main entry point"""
    # Get configuration from environment variables
    sheet_id = os.getenv('GOOGLE_SHEET_ID')
    creds = os.getenv('GOOGLE_CREDENTIALS')
    
    if not sheet_id:
        print("✗ Error: GOOGLE_SHEET_ID environment variable not set")
        sys.exit(1)
    
    if not creds:
        print("✗ Error: GOOGLE_CREDENTIALS environment variable not set")
        sys.exit(1)
    
    try:
        integrator = TEDtoSheetsIntegration(sheet_id, creds)
        integrator.run_update()
    except Exception as e:
        print(f"\n✗ Fatal error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
