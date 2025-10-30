import json

def restructure_data(input_data):
    """
    Restructure the processed data to match the new desired format.
    """
    restructured_data = []
    
    for entry in input_data:
        # Extract basic information
        term = entry.get('term', '')
        # Check both 'origin' and 'roman_numeral' fields for backward compatibility
        origin = entry.get('origin', entry.get('roman_numeral', ''))
        
        # Initialize the new structure
        new_entry = {
            "term": [term] if term else [],
            "origin": [origin] if origin else [],
            "definations": [],
            "subTerms": []
        }
        
        # Process main definitions
        main_definitions = entry.get('main_definitions', [])
        if main_definitions:
            definitions_array = []
            
            for main_def in main_definitions:
                definition_obj = {
                    "definition": "",  # Will be populated with main definition text
                    "sense_number": main_def.get('sense', ''),
                    "sample_terms": [],
                    "sample_sentences": []
                }
                
                # Process classified sentences
                classified_sentences = main_def.get('classified_sentences', [])
                sample_term_pairs = {}  # Track sample term and definition pairs
                main_definition_parts = []  # Collect main definition parts
                
                for sentence in classified_sentences:
                    classification = sentence.get('classification', '')
                    text = sentence.get('text', '')
                    
                    if classification == 'Main Definition':
                        main_definition_parts.append(text)
                    elif classification == 'Sample Sentence':
                        definition_obj["sample_sentences"].append({
                            "sentence": text
                        })
                    elif classification == 'Sample Term':
                        # Store sample term, will pair with definition later
                        original_text = sentence.get('original_text', '')
                        sample_term_pairs[original_text] = {
                            "term": text,
                            "defination": ""
                        }
                    elif classification == 'Sample Term Definition':
                        # Find and pair with corresponding sample term
                        original_text = sentence.get('original_text', '')
                        if original_text in sample_term_pairs:
                            sample_term_pairs[original_text]["defination"] = text
                
                # Combine main definition parts
                definition_obj["definition"] = "; ".join(main_definition_parts) if main_definition_parts else main_def.get('original_definition', '')
                
                # Add all sample term pairs to the definition object
                for pair in sample_term_pairs.values():
                    definition_obj["sample_terms"].append(pair)
                
                # Remove empty arrays for cleaner output
                if not definition_obj["sample_terms"]:
                    del definition_obj["sample_terms"]
                if not definition_obj["sample_sentences"]:
                    del definition_obj["sample_sentences"]
                
                definitions_array.append(definition_obj)
            
            new_entry["definations"].append(definitions_array)
        
        # Process sub-terms
        sub_terms = entry.get('sub_terms', [])
        if sub_terms:
            for sub_term_obj in sub_terms:
                subterm_name = sub_term_obj.get('sub_term', '')
                sub_definitions = sub_term_obj.get('definitions', [])
                
                subterm_entry = {
                    "subterm": subterm_name,
                    "definations": []
                }
                
                for sub_def in sub_definitions:
                    sense_obj = {
                        "sense": int(sub_def.get('sense', '0')) if sub_def.get('sense', '').isdigit() else sub_def.get('sense', ''),
                        "defination": "",  # Will be populated with main definition text
                        "sample_terms": [],
                        "sample_sentences": []
                    }
                    
                    # Process classified sentences for sub-terms
                    classified_sentences = sub_def.get('classified_sentences', [])
                    main_definition_parts = []  # Collect main definition parts
                    sample_term_pairs = {}  # Track sample term and definition pairs
                    
                    for sentence in classified_sentences:
                        classification = sentence.get('classification', '')
                        text = sentence.get('text', '')
                        
                        if classification == 'Main Definition':
                            main_definition_parts.append(text)
                        elif classification == 'Sample Sentence':
                            sense_obj["sample_sentences"].append({
                                "sentence": text
                            })
                        elif classification == 'Sample Term':
                            # Store sample term, will pair with definition later
                            original_text = sentence.get('original_text', '')
                            sample_term_pairs[original_text] = {
                                "term": text,
                                "defination": ""
                            }
                        elif classification == 'Sample Term Definition':
                            # Find and pair with corresponding sample term
                            original_text = sentence.get('original_text', '')
                            if original_text in sample_term_pairs:
                                sample_term_pairs[original_text]["defination"] = text
                    
                    # Combine main definition parts
                    sense_obj["defination"] = "; ".join(main_definition_parts) if main_definition_parts else sub_def.get('original_definition', '')
                    
                    # Add all sample term pairs to the sense object
                    for pair in sample_term_pairs.values():
                        sense_obj["sample_terms"].append(pair)
                    
                    # Remove empty arrays for cleaner output
                    if not sense_obj["sample_terms"]:
                        del sense_obj["sample_terms"]
                    if not sense_obj["sample_sentences"]:
                        del sense_obj["sample_sentences"]
                    
                    subterm_entry["definations"].append(sense_obj)
                
                new_entry["subTerms"].append(subterm_entry)
        
        # Clean up empty arrays
        if not new_entry["definations"]:
            del new_entry["definations"]
        if not new_entry["subTerms"]:
            del new_entry["subTerms"]
        
        restructured_data.append(new_entry)
    
    return restructured_data

# Load the processed data
print("Loading processed data...")
with open('processed_definitions.json', 'r', encoding='utf-8') as file:
    processed_data = json.load(file)

print(f"Total entries to restructure: {len(processed_data)}")

# Restructure the data
print("Restructuring data...")
restructured_data = restructure_data(processed_data)

# Save the restructured data
print("Saving restructured data...")
with open('restructured_definitions.json', 'w', encoding='utf-8') as file:
    json.dump(restructured_data, file, ensure_ascii=False, indent=2)

print(f"Done! Restructured data saved to 'restructured_definitions.json'")
print(f"Total entries restructured: {len(restructured_data)}")

# Show a sample of the new structure
if restructured_data:
    print("\nSample of new structure (first entry):")
    print(json.dumps(restructured_data[0], ensure_ascii=False, indent=2))
    
    # Show an entry with more content if available
    for i, entry in enumerate(restructured_data):
        if "definations" in entry and entry["definations"]:
            print(f"\nSample with content (entry {i+1}):")
            print(json.dumps(entry, ensure_ascii=False, indent=2))
            break
